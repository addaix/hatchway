# hatchway.config

Where hatchway keeps its configuration and its records, and how a profile is found.

Config: `$HATCHWAY_CONFIG_DIR` or `~/.config/hatchway/` (`config.toml`, the flag
files such as `allow-dispatch`, optional user profiles in `profiles/`).
Data: `$HATCHWAY_DATA_DIR` or `~/.local/share/hatchway/` (`calls.jsonl`, the
snapshot in `out/`, backups of files hatchway edited in `backups/`).

A profile name is looked up in three places, first found wins: the config folder’s
`profiles/`, then the folders installed packages contribute through the entry-point group
`hatchway.profiles` (so a product built on hatchway ships its own profiles, and every
machine that installs it finds them with no config line), then hatchway’s bundled ones.
`hatchway profiles` prints where each name resolves.

The config file is optional; every key has a default:

```default
profile = "claude-fleet"      # a bundled profile name, or a path to a .toml
path = ["/opt/bin"]           # prepended to PATH for the commands the gate runs
timeout = 120                 # seconds before a command is stopped
[roots]                       # directories file rules may serve, by name
ledger = "~/.local/share/crowsnest/ledger"
[dispatch]
roots = ["~/projects"]        # where a dispatch (spawn) may start a session
[trees.files]                 # folders a tree rule may list and read (hatchway.tree)
roots = { PP = "~/projects" }
deny = ["~/projects/clients"] # added to the built-in floor (keys, secrets, hidden files)
[snapshot]
to = ""                       # optional extra copy: a local dir or host:path (rsync)
```

### Module Attributes

| [`MAX_TIMEOUT`](#hatchway.config.MAX_TIMEOUT)                | far under what overflows the system's timers.                                                                                                                              |
|-----------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`DFLT_BUSY_WAIT`](#hatchway.config.DFLT_BUSY_WAIT)             | Seconds a concurrent call queues on the per-agent lock before it is answered `busy`.                                                                                       |
| [`MAX_BUSY_WAIT`](#hatchway.config.MAX_BUSY_WAIT)              | a call waiting holds an sshd session open.                                                                                                                                 |
| [`DFLT_BUSY_QUEUE`](#hatchway.config.DFLT_BUSY_QUEUE)            | How many calls per agent may wait at once; one more is answered `busy` straight away.                                                                                      |
| [`PROFILES_ENTRY_POINT_GROUP`](#hatchway.config.PROFILES_ENTRY_POINT_GROUP) | Entry-point group through which an installed package contributes a folder of profiles. Each entry point names a package (`module`) whose folder holds `*.toml` profiles::. |
| [`Changed`](#hatchway.config.Changed)                    | a rule's `match`, mapped to the name of the profile that changed it (dropped, narrowed or restated it), carried up through every profile that extends that one             |

### Functions

| `config_dir`()                                                                                 |                                                                                                                                                                                                                                                                         |
|------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`contributed_profile_dirs`](#hatchway.config.contributed_profile_dirs)([group])             | The profile folders installed packages contribute, in entry-point name order.                                                                                                                                                                                           |
| `data_dir`()                                                                                   |                                                                                                                                                                                                                                                                         |
| [`dropped_matches`](#hatchway.config.dropped_matches)([name_or_path, settings])     | The `match` of every rule a `drop` took away from this profile, here or in a base, each with the name (file stem) of the profile that last changed it: the one whose `drop` it was, or one that kept another base's form of it (none for a profile that drops nothing). |
| [`dropped_rules`](#hatchway.config.dropped_rules)([name_or_path, settings])       | [`dropped_matches()`](#hatchway.config.dropped_matches), each with the rule itself as the profile it was dropped from served it (its flags, value flags and positionals): `hatchway check-profile` tries each form of it, not only its bare words (#159).    |
| [`load_profile`](#hatchway.config.load_profile)([name_or_path, settings, check]) | The profile, with `extends` resolved.                                                                                                                                                                                                                                   |
| [`load_settings`](#hatchway.config.load_settings)(\*[, config_file])              | Read `config.toml` (absent is fine) into [`Settings`](#hatchway.config.Settings).                                                                                                                                                                     |
| [`narrowed_rules`](#hatchway.config.narrowed_rules)([name_or_path, settings])      | Each rule a `[[narrow]]` narrowed, here or in a base, as it was before any narrow (its own `also` patterns kept): `hatchway check-profile` asks what the narrow took away, and only of rules a narrow touched (#170).                                                   |
| [`profile_candidates`](#hatchway.config.profile_candidates)(name, \*[, settings])      | Every file named `<name>.toml` in [`profile_dirs()`](#hatchway.config.profile_dirs), in lookup order.                                                                                                                                                     |
| [`profile_dirs`](#hatchway.config.profile_dirs)(\*[, settings])                  | Where a profile name is looked up, first found wins: config, contributed, bundled.                                                                                                                                                                                      |
| [`profile_path`](#hatchway.config.profile_path)(name_or_path, \*[, settings])    | A profile by path, else the first `<name>.toml` in [`profile_dirs()`](#hatchway.config.profile_dirs).                                                                                                                                                     |

### Classes

| [`Settings`](#hatchway.config.Settings)([profile, path, timeout, ...])   | The resolved configuration the gate and the snapshot run with.   |
|--------------------------------------------------------------------------------------------|------------------------------------------------------------------|

### Exceptions

| [`ProfileError`](#hatchway.config.ProfileError)   | A profile refused when it loads, its message naming the file the refusal is in.                                                                                                                                                                                                                           |
|-----------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`RootRefusal`](#hatchway.config.RootRefusal)    | As root, a refusal to run or point root at something another user can change ([`hatchway.install.hatchway_bin()`](hatchway.install.html.md#hatchway.install.hatchway_bin)): the CLI prints it as one line, as it does a [`ProfileError`](#hatchway.config.ProfileError). |
| [`UnitNotWritten`](#hatchway.config.UnitNotWritten) | A file of a launchd or systemd job, or the `config.toml` of `setup`, that cannot be written, with its path and why ([`hatchway.jobs.load_user_job()`](hatchway.jobs.html.md#hatchway.jobs.load_user_job)).                                                                          |

### hatchway.config.Changed

a rule’s `match`, mapped to the name of the profile that changed it (dropped, narrowed
or restated it), carried up through every profile that extends that one

alias of [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), …], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.config.DFLT_BUSY_QUEUE *= 4*

How many calls per agent may wait at once; one more is answered `busy` straight away.

### hatchway.config.DFLT_BUSY_WAIT *= 30*

Seconds a concurrent call queues on the per-agent lock before it is answered `busy`.

### hatchway.config.MAX_BUSY_WAIT *= 300*

a call waiting holds an sshd session open.

* **Type:**
  The most seconds a `busy_wait` may name

### hatchway.config.MAX_TIMEOUT *= 86400*

far under what overflows the system’s timers.

* **Type:**
  The most seconds a `timeout` may name (a day)

### hatchway.config.PROFILES_ENTRY_POINT_GROUP *= 'hatchway.profiles'*

Entry-point group through which an installed package contributes a folder of profiles.
Each entry point names a package (`module`) whose folder holds `*.toml` profiles:

```default
[project.entry-points."hatchway.profiles"]
bosun = "bosun_fleet.data.profiles"
```

### *exception* hatchway.config.ProfileError

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A profile refused when it loads, its message naming the file the refusal is in.

A `ValueError`, as every load refusal is, so a caller catching that still does.

### *exception* hatchway.config.RootRefusal

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

As root, a refusal to run or point root at something another user can change
([`hatchway.install.hatchway_bin()`](hatchway.install.html.md#hatchway.install.hatchway_bin)): the CLI prints it as one line, as it does a
[`ProfileError`](#hatchway.config.ProfileError). Here, beside it, so the CLI catches it without importing the
installer on the gate’s path.

### *class* hatchway.config.Settings(profile='claude-fleet', path=list(), timeout=120, busy_wait=30, busy_queue=4, roots=dict(), dispatch_roots=list(), trees=dict(), snapshot_to='', mcp_default='on', config_dir=config_dir(), data_dir=data_dir())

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

### *exception* hatchway.config.UnitNotWritten

Bases: [`OSError`](https://docs.python.org/3/builtins/exceptions.html#OSError)

A file of a launchd or systemd job, or the `config.toml` of `setup`, that cannot be
written, with its path and why ([`hatchway.jobs.load_user_job()`](hatchway.jobs.html.md#hatchway.jobs.load_user_job)). Here for the reason [`RootRefusal`](#hatchway.config.RootRefusal) is.

### hatchway.config.contributed_profile_dirs(group='hatchway.profiles')

The profile folders installed packages contribute, in entry-point name order.

Each entry point’s value is a dotted package name; its folder is found without
importing it (`_folder_of()`). A contribution whose folder cannot be found is
skipped with a line on stderr: one broken package must not stop the gate answering
with every other profile. Read once per process (`cache_clear()` to read again): the
gate is a new process per call and sees an install at once; a long-lived server (the
MCP connector) sees one after a restart.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.config.dropped_matches(name_or_path='claude-fleet', `*`, settings=None)

The `match` of every rule a `drop` took away from this profile, here or in a base,
each with the name (file stem) of the profile that last changed it: the one whose `drop`
it was, or one that kept another base’s form of it (none for a profile that drops nothing).

A rule the profile serves again (restated by `[[rule]]`) is not listed.
`hatchway check-profile` asks of each whether another rule still allows its request.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.config.dropped_rules(name_or_path='claude-fleet', `*`, settings=None)

[`dropped_matches()`](#hatchway.config.dropped_matches), each with the rule itself as the profile it was dropped from
served it (its flags, value flags and positionals): `hatchway check-profile` tries
each form of it, not only its bare words (#159).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)], [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### hatchway.config.load_profile(name_or_path='claude-fleet', `*`, settings=None, check=False)

The profile, with `extends` resolved.

`check=True` also fills `Profile.warnings` with what
[`hatchway.check.check_profile()`](hatchway.check.html.md#hatchway.check.check_profile) finds (a rule redefined from a bundled one, a class
dropped, or a refusal at load, which loads the profile a second time). It is for
long-lived callers that can say so (the MCP server, `setup`), not the gate, which is
a new process per request and must not pay for it or print it.

* **Return type:**
  [`Profile`](hatchway.policy.html.md#hatchway.policy.Profile)

### hatchway.config.load_settings(`*`, config_file=None, \*\*overrides)

Read `config.toml` (absent is fine) into [`Settings`](#hatchway.config.Settings).

* **Return type:**
  [`Settings`](#hatchway.config.Settings)

### hatchway.config.narrowed_rules(name_or_path='claude-fleet', `*`, settings=None)

Each rule a `[[narrow]]` narrowed, here or in a base, as it was before any narrow
(its own `also` patterns kept): `hatchway check-profile` asks what the narrow took
away, and only of rules a narrow touched (#170).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.config.profile_candidates(name, `*`, settings=None)

Every file named `<name>.toml` in [`profile_dirs()`](#hatchway.config.profile_dirs), in lookup order.

The first is what `name` means; a later one is what that first one shadows (and what a
profile of the same name extends: `extends = "claude-ai"` in a local `claude-ai.toml`).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### hatchway.config.profile_dirs(`*`, settings=None)

Where a profile name is looked up, first found wins: config, contributed, bundled.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### hatchway.config.profile_path(name_or_path, `*`, settings=None)

A profile by path, else the first `<name>.toml` in [`profile_dirs()`](#hatchway.config.profile_dirs).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)
