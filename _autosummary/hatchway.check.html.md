# hatchway.check

Check a private profile against the rules it shadows.

A machine’s private profile that redefines a bundled rule (to narrow its repository pattern,
say) replaces it whole, so a later fix to the bundled rule never reaches that machine, and a
restated rule without `class` quietly becomes a `read` rule, outside the gate of its
class. [`check_profile()`](#hatchway.check.check_profile) finds both: for each rule a profile file defines it looks for a
rule of the same `tool` (else the same `match`) in the reference profiles, which are the
ones installed packages contribute and the bundled ones, and reports what differs.

A reference profile is never checked against itself; a rule whose only differences are the
patterns a private profile is allowed to narrow (`positional_pattern`, a value flag’s
`pattern`) is still reported, as a copy that will not follow fixes, but says so.

```pycon
>>> Finding("p", "read_issue", "shadows", "restates a bundled rule").line()
'p: read_issue: shadows: restates a bundled rule'
```

### Module Attributes

| [`NARROWABLE`](#hatchway.check.NARROWABLE)    | `rule` fields a private profile may narrow without losing the bundled behaviour.   |
|----------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`INFORMATIONAL`](#hatchway.check.INFORMATIONAL) | Finding kinds that report what a profile does without calling it a problem.        |

### Functions

| [`check_profile`](#hatchway.check.check_profile)([name_or_path, settings])   | What the profile file `name_or_path` (default: the configured one) does to the rules it shadows.   |
|--------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------|

### Classes

| [`Finding`](#hatchway.check.Finding)(profile, rule, kind, message)   | One thing a profile file does that its reader should know about.   |
|------------------------------------------------------------------------------------------|--------------------------------------------------------------------|

### *class* hatchway.check.Finding(profile, rule, kind, message)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One thing a profile file does that its reader should know about.

#### *property* informational *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

Said for the reader’s benefit; neither `--strict` nor a load warning counts it.

### hatchway.check.INFORMATIONAL *= frozenset({'narrows'})*

Finding kinds that report what a profile does without calling it a problem.

### hatchway.check.NARROWABLE *= frozenset({'positional_also', 'positional_pattern'})*

`rule` fields a private profile may narrow without losing the bundled behaviour.

### hatchway.check.check_profile(name_or_path=None, , settings=None)

What the profile file `name_or_path` (default: the configured one) does to the rules it shadows.

A profile that is itself contributed or bundled has nothing to shadow and gives `[]`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Finding`](#hatchway.check.Finding)]
