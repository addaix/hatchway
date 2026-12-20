# hatchway.apply

Change a machine’s private profile and prove the change, or put it back.

`hatchway profile apply PATCH.toml --expect-allowed FILE --expect-refused FILE` does what
the owner’s two one-off scripts did, once: read the machine’s private profile, replace the
rules the patch names (by `match`, exactly as `extends` merges them), create a flag file
if asked, then decide every expected request and compare. It is a dry run unless told to
apply: the dry run builds the result in a scratch copy of the config folder, so nothing real
changes. An apply backs the profile up first and restores it (and removes a flag it created)
when any expectation fails, then says which.

`--flag NAME` creates the flag file `allow-NAME` (a gated class’s `requires_flag`) when applying.

A patch is a profile fragment: `[[rule]]` tables, and `[classes.NAME]` tables, nothing
else. Its text is kept as written, so a reviewer reads the file that is applied.

### Functions

| [`apply_patch`](#hatchway.apply.apply_patch)(patch, \*[, expect_allowed, ...])   | Merge `patch` into the private profile `profile` (default: the configured one) and check the expectations.                |
|--------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------|
| [`merge_text`](#hatchway.apply.merge_text)(current, patch)                      | `current` with the patch's tables in: a rule replaces the rule with the same `match`, a class table the same class table. |
| [`read_requests`](#hatchway.apply.read_requests)(path)                             | One request per line of `path`; blank lines and lines starting with `#` are skipped.                                      |

### Exceptions

| [`PatchError`](#hatchway.apply.PatchError)   | The patch or the profile it is applied to is not something this command can merge.   |
|---------------------------------------------------------------|--------------------------------------------------------------------------------------|

### *exception* hatchway.apply.PatchError

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

The patch or the profile it is applied to is not something this command can merge.

### hatchway.apply.apply_patch(patch, `*`, expect_allowed=(), expect_refused=(), flag=None, profile=None, apply=False, settings)

Merge `patch` into the private profile `profile` (default: the configured one) and check the expectations.

Without `apply` the result is computed in a scratch copy of the config folder and
nothing real changes. With it, the profile is backed up, written, checked as the gate
will see it, and restored (a flag this call created removed too) when any expectation
fails. `mode` in the result is `dry-run`, `applied` or `restored`; `ok` says
whether every expectation held.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.apply.merge_text(current, patch)

`current` with the patch’s tables in: a rule replaces the rule with the same `match`, a class table the same class table.

Returns the new text and `{"replaced": [...], "added": [...]}` (rule matches and
class names). Everything else in `current` is kept as written.

```pycon
>>> new, report = merge_text(
...     '[[rule]]\nmatch = ["a"]\nargv = ["a"]\n',
...     '[[rule]]\nmatch = ["a"]\nargv = ["a", "-q"]\n',
... )
>>> report, new.count("[[rule]]"), '"-q"' in new
({'replaced': ['a'], 'added': []}, 1, True)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.apply.read_requests(path)

One request per line of `path`; blank lines and lines starting with `#` are skipped.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
