# hatchway.policy

The allowlist: which command lines an outside agent may run, decided without running anything.

A *profile* is data (a TOML file) listing *rules*. A rule names the words the agent
sends (`match`), what actually runs (`argv`), and exactly which extra flags and
positional arguments it may add. Everything not described is refused. Deciding is a
pure function of the request string, the profile and a little context (which flag
files exist, which directories dispatch may use), so it is tested without a shell.

```pycon
>>> profile = Profile.from_dict({
...     "rule": [
...         {"match": ["crowsnest", "triage"], "argv": ["crowsnest", "triage", "-a"],
...          "flags": ["-q", "--json"]},
...     ]
... })
>>> decide("crowsnest triage -q", profile).argv
('crowsnest', 'triage', '-a', '-q')
>>> decide("crowsnest triage; rm -rf ~", profile).allowed
False
```

### Module Attributes

| [`MAX_REQUEST_CHARS`](#hatchway.policy.MAX_REQUEST_CHARS)   | the whole request, less the text of a rule's `stdin` flag.                                                                                                                                                                                                                                                                                                                                              |
|----------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`MAX_STDIN_CHARS`](#hatchway.policy.MAX_STDIN_CHARS)     | it never becomes an argument of the command.                                                                                                                                                                                                                                                                                                                                                            |
| [`MAX_REQUEST_BYTES`](#hatchway.policy.MAX_REQUEST_BYTES)   | The longest request in bytes, quoted and encoded as it is sent.                                                                                                                                                                                                                                                                                                                                         |
| [`PROFILE_KEYS`](#hatchway.policy.PROFILE_KEYS)        | The keys each table of a profile may carry.                                                                                                                                                                                                                                                                                                                                                             |
| [`EXTENDING_KEYS`](#hatchway.policy.EXTENDING_KEYS)      | The keys only a profile *file* carries, resolved away before the profile is built.                                                                                                                                                                                                                                                                                                                      |
| [`NARROW_KEYS`](#hatchway.policy.NARROW_KEYS)         | the rule it names and the two kinds of pattern.                                                                                                                                                                                                                                                                                                                                                         |
| [`MCP_MODES`](#hatchway.policy.MCP_MODES)           | How a class that is not `read` may be reached over MCP (`[classes.NAME] mcp = ...`): `flag` (the default: only while the file `allow-mcp-NAME` exists in the config folder), `on` (the profile says the class is safe without anyone present: reversible, audited), `confirm` (asked of a person at each call, through an injected confirmer: fails closed when none is wired), `off` (never over MCP). |

### Functions

| [`decide`](#hatchway.policy.decide)(request, profile, \*[, flags_present, ...])   | Decide what to do with `request` (the agent's command line, as SSH hands it).                                                                                       |
|-------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`describe`](#hatchway.policy.describe)(profile)                                    | One line per rule, for the `help` answer an agent gets.                                                                                                             |
| [`duplicate_flag_names`](#hatchway.policy.duplicate_flag_names)(flags, value_flags)             | The first name that appears twice among a rule's `flags` and its value flags' names, else ''.                                                                       |
| [`effective_mcp_mode`](#hatchway.policy.effective_mcp_mode)(rule, profile, \*[, default])     | How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`, `flag` or `off`; `default` (the machine's `[mcp] default`) when its class says nothing. |
| [`flag_names`](#hatchway.policy.flag_names)(flags)                                    | The flag file names in `flags`, as one set: the one reading every check of a flag uses.                                                                             |
| [`fullmatches`](#hatchway.policy.fullmatches)(pattern, value[, also])                  | Whether `value` fullmatches `pattern` and every pattern of `also` (the narrowings).                                                                                 |
| [`is_match`](#hatchway.policy.is_match)(match)                                      | Whether `match` is what a rule's `match` must be: a non-empty list of non-empty strings.                                                                            |
| [`profile_parts`](#hatchway.policy.profile_parts)(d, \*[, name])                         | The fields of a [`Profile`](#hatchway.policy.Profile) read from one table, each checked for its keys and type.                                   |
| [`refuse_unknown_keys`](#hatchway.policy.refuse_unknown_keys)(d, known, where)                 | A `ValueError` naming `where` and the first key of `d` that `known` lacks, if any.                                                                                  |
| [`repeated_matches`](#hatchway.policy.repeated_matches)(matches)                            | Each `match` that appears more than once, in the order of its second appearance.                                                                                    |
| [`str_list`](#hatchway.policy.str_list)(value, where[, what])                       | `value` as a tuple when it is a list of strings, else a `ValueError` naming `where`.                                                                                |
| [`tables`](#hatchway.policy.tables)(d, key, where)                                | `d[key]` when it is a list of tables (a bare table or string is refused).                                                                                           |
| [`tool_name`](#hatchway.policy.tool_name)(tool, match)                               | The name a rule is served under: its `tool` key, else its words joined by underscores.                                                                              |

### Classes

| [`Decision`](#hatchway.policy.Decision)(allowed, request[, reason, rule, ...])   | What the gate does with a request: run `argv`, print `path`, or refuse.                                                |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------|
| [`Profile`](#hatchway.policy.Profile)(rules[, classes, name, snapshot, ...])    | A named set of rules plus the gating of their classes.                                                                 |
| [`Rule`](#hatchway.policy.Rule)(match[, argv, kind, klass, flags, ...])      | One allowed command shape.                                                                                             |
| [`ValueFlag`](#hatchway.policy.ValueFlag)(names[, pattern, free, ...])            | A flag that takes one value, checked against `pattern` (or free text, or a directory under one of the dispatch roots). |

### Exceptions

| [`DuplicateFlagName`](#hatchway.policy.DuplicateFlagName)   | A rule names the same flag twice (see [`duplicate_flag_names()`](#hatchway.policy.duplicate_flag_names)).   |
|----------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------|

### *class* hatchway.policy.Decision(allowed, request, reason='', rule=None, argv=(), path='', stdin=None, located=None, quotes=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What the gate does with a request: run `argv`, print `path`, or refuse.

#### located *: [object](https://docs.python.org/3/builtins/functions.html#object)* *= None*

a `tree` rule’s checked path (`tree.Located`), carried to the gate that opens it

#### quotes *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

not for the log of a rule
whose words may be private

* **Type:**
  a refusal whose `reason` quotes a word of the request

### *exception* hatchway.policy.DuplicateFlagName

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A rule names the same flag twice (see [`duplicate_flag_names()`](#hatchway.policy.duplicate_flag_names)).

### hatchway.policy.EXTENDING_KEYS *= frozenset({'drop', 'extends', 'narrow'})*

The keys only a profile *file* carries, resolved away before the profile is built.

### hatchway.policy.MAX_REQUEST_BYTES *= 120000*

The longest request in bytes, quoted and encoded as it is sent. Over SSH a request is one
argument, then one environment string, and Linux refuses either over 128 KiB; the rest is
room for the variable’s name and a marker word (`hatchway.gate.mark_request()`).

### hatchway.policy.MAX_REQUEST_CHARS *= 8192*

the whole request, less the text of a rule’s `stdin` flag.

* **Type:**
  The longest command line

### hatchway.policy.MAX_STDIN_CHARS *= 32000*

it never becomes an argument of the command.

* **Type:**
  The longest text for a rule’s `stdin` flag

### hatchway.policy.MCP_MODES *= ('on', 'confirm', 'flag', 'off')*

How a class that is not `read` may be reached over MCP (`[classes.NAME] mcp = ...`):
`flag` (the default: only while the file `allow-mcp-NAME` exists in the config folder),
`on` (the profile says the class is safe without anyone present: reversible, audited),
`confirm` (asked of a person at each call, through an injected confirmer: fails closed
when none is wired), `off` (never over MCP). Strictest last.

### hatchway.policy.NARROW_KEYS *= frozenset({'positional_pattern', 'tool', 'value_flags'})*

the rule it names and the two kinds of pattern.

* **Type:**
  What a `[[narrow]]` table may carry

### hatchway.policy.PROFILE_KEYS *= frozenset({'classes', 'instructions', 'name', 'rule', 'serve', 'snapshot'})*

The keys each table of a profile may carry. Any other key is refused when the profile loads:
an unknown key would be ignored, and some ignored keys widen access (`require_flag` for
`requires_flag` leaves a class with no gate; `rejects` for `reject` drops a value
flag’s refusals). Every load error is a `ValueError` (a `TypeError` would slip past the
loaders’ `except ValueError`), named by the table it is in.

### *class* hatchway.policy.Profile(rules, classes=dict(), name='', snapshot=(), instructions='', serve=(), warnings=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A named set of rules plus the gating of their classes.

#### rule_for(tokens)

The rule with the longest `match` that prefixes `tokens`.

* **Return type:**
  [`Rule`](#hatchway.policy.Rule) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### serve *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

the classes a connector over this profile offers when the caller names none (empty:
reading only). A profile made for one purpose (`listening`) says so here.

#### warnings *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

what [`hatchway.check.check_profile()`](hatchway.check.html.md#hatchway.check.check_profile) found when the profile was loaded with
`check=True` (one line each); empty otherwise. Never consulted by a decision.

### *class* hatchway.policy.Rule(match, argv=(), kind='exec', klass='read', flags=frozenset({}), value_flags=(), max_positional=0, min_positional=0, positional_pattern='[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}', root='', help='', tool='', arg='', param='', stdin='', reply='', tail=(), positional_also=(), tree='', action='', withhold=False)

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

### *class* hatchway.policy.ValueFlag(names, pattern='[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}', free=False, path_under_roots=False, required=False, reject=(), also=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A flag that takes one value, checked against `pattern` (or free text, or a
directory under one of the dispatch roots). `required`: a request without it is
refused (a close that must carry its comment, say). `reject`: pairs of (regex,
reason); a value any regex finds (`re.search`) is refused with that reason, which
says what to send instead (a handoff body that carries a note to the person, say).
The patterns are the profile’s data, so a profile adds a check without code.

#### also *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

a value must fullmatch every one as well

* **Type:**
  narrowings of `pattern` (`[[narrow]]`)

#### *classmethod* from_dict(d, `*`, where='')

A value flag from its table; `where` names what holds it (`rule ['gh', 'x']`).

* **Return type:**
  [`ValueFlag`](#hatchway.policy.ValueFlag)

#### rejection(value)

The reason of the first `reject` pattern found in `value`, else ‘’.

```pycon
>>> vf = ValueFlag(("--text",), free=True, reject=((r"(?im)^paste this", "no"),))
>>> vf.rejection("Paste this into a chat:\nhello"), vf.rejection("hello")
('no', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.policy.decide(request, profile, `*`, flags_present=frozenset({}), dispatch_roots=(), roots=None, trees=None, expect=(), expect_class='', expect_mode='', mcp_default='on')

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

`expect_mode` (the mode the tool serves that rule in, [`effective_mcp_mode()`](#hatchway.policy.effective_mcp_mode) of the tool’s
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
  [`Decision`](#hatchway.policy.Decision)

### hatchway.policy.describe(profile)

One line per rule, for the `help` answer an agent gets.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.policy.duplicate_flag_names(flags, value_flags)

The first name that appears twice among a rule’s `flags` and its value flags’ names, else ‘’.

A repeated name is ambiguous (`--a v --b w` refused as “given twice”; a name that is
both boolean and value lets `--both --both=1` through), so a rule may not carry one.

```pycon
>>> duplicate_flag_names(["-q"], [ValueFlag(("--a",)), ValueFlag(("--a", "--b"))])
'--a'
>>> duplicate_flag_names(["--both"], [ValueFlag(("--both",))])
'--both'
>>> duplicate_flag_names(["-q"], [ValueFlag(("--a", "-a"))])
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.policy.effective_mcp_mode(rule, profile, `*`, default='on')

How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`,
`flag` or `off`; `default` (the machine’s `[mcp] default`) when its class says nothing.

```pycon
>>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
>>> effective_mcp_mode(p.rules[0], p)
'confirm'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.policy.flag_names(flags)

The flag file names in `flags`, as one set: the one reading every check of a flag uses.

A string is refused rather than read as its letters (or tested by substring, where
`"allow-mcp-w" in "allow-mcp-write"` would be true).

```pycon
>>> sorted(flag_names(["allow-mcp-w", "allow-mcp-w"]))
['allow-mcp-w']
>>> flag_names("allow-mcp-w")
Traceback (most recent call last):
...
TypeError: flags are a set of flag file names, not a string
```

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.policy.fullmatches(pattern, value, also=())

Whether `value` fullmatches `pattern` and every pattern of `also` (the narrowings).

```pycon
>>> fullmatches("[a-z]+", "abc", ("[a-c]+",)), fullmatches("[a-z]+", "xyz", ("[a-c]+",))
(True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.policy.is_match(match)

Whether `match` is what a rule’s `match` must be: a non-empty list of non-empty strings.

```pycon
>>> [is_match(m) for m in (["gh", "issue"], [], [""], [1], "gh", [["x"]])]
[True, False, False, False, False, False]
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.policy.profile_parts(d, `*`, name='')

The fields of a [`Profile`](#hatchway.policy.Profile) read from one table, each checked for its keys and type.

What one profile file can be refused for on its own, before `extends` merges it with
another, so a refusal names the file it is in. `Profile.from_dict()` adds what only the
whole profile can tell (a match given twice, a class with no table).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.policy.refuse_unknown_keys(d, known, where)

A `ValueError` naming `where` and the first key of `d` that `known` lacks, if any.

```pycon
>>> refuse_unknown_keys({"requires_flag": "x"}, CLASS_KEYS, "class 'w'")
>>> refuse_unknown_keys({"require_flag": "x"}, CLASS_KEYS, "class 'w'")
Traceback (most recent call last):
...
ValueError: class 'w': unknown key 'require_flag' (did you mean 'requires_flag'?); known: destructive, mcp, requires_flag
```

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.policy.repeated_matches(matches)

Each `match` that appears more than once, in the order of its second appearance.

```pycon
>>> repeated_matches([["a"], ["a", "b"], ["a"], ["c"], ["a"]])
[('a',)]
>>> repeated_matches([["a"], ["a", "b"]])
[]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]]

### hatchway.policy.str_list(value, where, what='strings')

`value` as a tuple when it is a list of strings, else a `ValueError` naming `where`.

A bare string is refused: it would load as its characters.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.policy.tables(d, key, where)

`d[key]` when it is a list of tables (a bare table or string is refused).

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.policy.tool_name(tool, match)

The name a rule is served under: its `tool` key, else its words joined by underscores.

The one spelling every name lookup uses (an MCP tool, a `drop`, a `[[narrow]]`), so a
name the operator reads in one place finds the same rule in another.

```pycon
>>> tool_name("", ["gh", "issue", "list"]), tool_name("issues", ["gh", "issue", "list"])
('gh_issue_list', 'issues')
>>> tool_name("", ["crowsnest", "--brief"])
'crowsnest___brief'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
