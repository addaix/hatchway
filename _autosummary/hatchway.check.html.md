# hatchway.check

Check a private profile against the rules it shadows.

A machine’s private profile that redefines a bundled rule (to narrow its repository pattern,
say) replaces it whole, so a later fix to the bundled rule never reaches that machine, and a
restated rule without `class` quietly becomes a `read` rule, outside the gate of its
class. [`check_profile()`](#hatchway.check.check_profile) finds both: for each rule a profile file defines it looks for a
rule of the same `tool` (else the same `match`) in the reference profiles, which are the
ones installed packages contribute and the bundled ones, and reports what differs.

A reference profile is never checked against itself; a rule whose only differences are its
patterns (`positional_pattern`, a value flag’s `pattern`) is still reported, as a copy that
will not follow fixes, and says so. Whether a restated pattern narrows the bundled one or widens
it is not decided here (no regular-expression comparison is): it is labelled `(pattern)`, and
the finding points at `[[narrow]]`, which keeps the bundled pattern beside the new one and so
can only narrow.

```pycon
>>> Finding("p", "read_issue", "shadows", "restates a bundled rule").line()
'p: read_issue: shadows: restates a bundled rule'
```

### Module Attributes

| [`PATTERN_FIELDS`](#hatchway.check.PATTERN_FIELDS)   | listed apart, since a restated pattern may narrow the bundled rule (what a private profile is for) or widen it, which this check cannot tell.                                 |
|-------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`PLACEHOLDERS`](#hatchway.check.PLACEHOLDERS)     | values tried for a positional or a flag's value when a check needs one the rule accepts: the first that fits the pattern is used (no general way to make a value fit a regex) |
| [`INFORMATIONAL`](#hatchway.check.INFORMATIONAL)    | Finding kinds that report what a profile does without calling it a problem.                                                                                                   |
| [`REFUSED_AT_LOAD`](#hatchway.check.REFUSED_AT_LOAD)  | the gate would refuse every request.                                                                                                                                          |

### Functions

| [`check_profile`](#hatchway.check.check_profile)([name_or_path, settings])   | What the profile file `name_or_path` (default: the configured one) does to the rules it shadows, and whether it loads at all.   |
|--------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------|

### Classes

| [`Finding`](#hatchway.check.Finding)(profile, rule, kind, message)   | One thing a profile file does that its reader should know about.   |
|------------------------------------------------------------------------------------------|--------------------------------------------------------------------|

### *class* hatchway.check.Finding(profile, rule, kind, message)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One thing a profile file does that its reader should know about.

#### *property* informational *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

Said for the reader’s benefit; neither `--strict` nor a load warning counts it.

#### kind *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

“shadows”, “drops-class”, “drop-still-allowed”, “narrow-still-allowed”,
“duplicate-name”, “duplicate-match”, “invalid”, “never-allowed”, “not-served”,
“ignored”, or “narrows” (informational)

#### *property* refused_at_load *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

The profile does not load at all, so `check-profile` fails even without `--strict`.

### hatchway.check.INFORMATIONAL *= frozenset({'narrows'})*

Finding kinds that report what a profile does without calling it a problem.

### hatchway.check.PATTERN_FIELDS *= frozenset({'positional_also', 'positional_pattern'})*

listed apart, since a restated pattern may narrow the
bundled rule (what a private profile is for) or widen it, which this check cannot tell.

* **Type:**
  `rule` fields that hold patterns

### hatchway.check.PLACEHOLDERS *= ('x', 'a', '1', 'main', 'file.txt', 'x/y', 'x-1', 'A')*

values tried for a positional or a flag’s value when a check needs one the rule accepts:
the first that fits the pattern is used (no general way to make a value fit a regex)

### hatchway.check.REFUSED_AT_LOAD *= frozenset({'duplicate-match', 'duplicate-name', 'invalid'})*

the gate would refuse every request.

* **Type:**
  Finding kinds the profile is refused for when it loads

### hatchway.check.check_profile(name_or_path=None, `*`, settings=None)

What the profile file `name_or_path` (default: the configured one) does to the rules it
shadows, and whether it loads at all.

A profile that is itself contributed or bundled has nothing to shadow, but is still
checked for what would refuse it (and so every profile that extends it).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Finding`](#hatchway.check.Finding)]
