# hatchway.install

Putting a hatch on a machine: the `authorized_keys` line, the snapshot timer, the skills.

Every function here is idempotent, backs a file up before changing it (into
`<data>/backups/`), and has a `dry_run` that says what it would do.

### Module Attributes

| [`TAILNET_WORD`](#hatchway.install.TAILNET_WORD)   | the whole tailnet range, on purpose.   |
|-----------------------------------------------------------------|----------------------------------------|

### Functions

| [`authorize`](#hatchway.install.authorize)(public_key, \*, agent[, profile, ...])   | Add (or confirm) the gate's line for `public_key`, keeping every other line.                                                                   |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------|
| `backup`(path, \*, settings)                                                                        |                                                                                                                                                |
| [`check_keys`](#hatchway.install.check_keys)([authorized_keys])                      | The gate's lines in `authorized_keys` whose `from=` admits more than one machine.                                                              |
| [`from_warning`](#hatchway.install.from_warning)(from_)                                | Why a `from=` value is wider than one machine, or `""` when it is not.                                                                         |
| [`hatchway_bin`](#hatchway.install.hatchway_bin)()                                     | The absolute path of this install's `hatchway` script, for the forced command.                                                                 |
| [`install_schedule`](#hatchway.install.install_schedule)(\*[, every, dry_run, ...])        | Run the snapshot every `every` seconds.                                                                                                        |
| [`install_skills`](#hatchway.install.install_skills)(\*[, homes, force, dry_run])        | Link the bundled skills (and agents, if any) into each Claude home.                                                                            |
| [`key_line`](#hatchway.install.key_line)(public_key, \*, agent[, profile, ...])    | The `authorized_keys` line that confines `public_key` to the gate.                                                                             |
| [`refuse_whenthen_as_root`](#hatchway.install.refuse_whenthen_as_root)()                          | As root, a `ValueError` (a refusal) unless whenthen's store would be root's own.                                                               |
| [`resolve_from`](#hatchway.install.resolve_from)(spec)                                 | The `from=` value a `--from` argument means: `tailnet` is the whole Tailscale range, anything else is used as given.                           |
| [`revoke`](#hatchway.install.revoke)(agent, \*[, authorized_keys, dry_run, ...]) | Remove every line whose forced command is the gate for `agent`.                                                                                |
| [`schedule_status`](#hatchway.install.schedule_status)()                                  | Who schedules the snapshot, and its state: the whenthen job when there is one.                                                                 |
| [`schedule_units`](#hatchway.install.schedule_units)(\*[, every, binary, platform, ...]) | The files that run `hatchway snapshot` every `every` seconds, for this OS (`platform`) under `home`.                                           |
| [`schedule_via_whenthen`](#hatchway.install.schedule_via_whenthen)(\*[, every, source, ...])    | Register the snapshot as a whenthen job; take over from this package's own OS timer.                                                           |
| [`self_test`](#hatchway.install.self_test)(\*[, settings])                          | Run the gate as sshd would (empty environment) on one allowed and one forbidden request.                                                       |
| [`setup`](#hatchway.install.setup)(public_key, \*, agent[, every, skills, ...]) | Everything a machine needs, in order, stopping before the key if the gate fails: config, self-test, authorize, snapshot and its timer, skills. |
| [`whenthen_available`](#hatchway.install.whenthen_available)(\*[, python])                   | True when `python -m whenthen --help` works under the interpreter this package runs in.                                                        |
| [`write_config`](#hatchway.install.write_config)(\*[, tools, profile, settings])       | Write `config.toml` with `path` set to where `tools` live, unless one exists.                                                                  |

### hatchway.install.TAILNET_WORD *= 'tailnet'*

the whole tailnet range, on purpose.

* **Type:**
  What `--from` may say instead of an address list

### hatchway.install.authorize(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', authorized_keys='~/.ssh/authorized_keys', replace=False, dry_run=False, settings=None)

Add (or confirm) the gate’s line for `public_key`, keeping every other line.

Returns `{"action": "added" | "ok" | "replaced" | "conflict", ...}`, plus
`"warnings"` when `from_` admits more than one machine (see [`from_warning()`](#hatchway.install.from_warning)).
A line for the same key with different options is a `conflict` unless `replace`.
The command line asks for `--from` (an address, or `tailnet`) or `--anywhere`
rather than defaulting; this function keeps the tailnet range as its default.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.check_keys(authorized_keys='~/.ssh/authorized_keys')

The gate’s lines in `authorized_keys` whose `from=` admits more than one machine.

Each finding is `{"line": <1-based number>, "agent": ..., "warning": ...}`; nothing is
changed. Lines that are not the gate’s are ignored.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.install.from_warning(from_)

Why a `from=` value is wider than one machine, or `""` when it is not.

Each entry is read as an address or network: a prefix shorter than a single host, or a
`*`/`?` wildcard, admits more than one machine. A `!` entry only narrows.

```pycon
>>> from_warning("100.101.102.103")
''
>>> "whole" in from_warning(TAILNET_FROM)
True
>>> bool(from_warning("100.64.0.0/11")), bool(from_warning("100.*")), bool(from_warning("::/0"))
(True, True, True)
>>> "every IPv4" in from_warning("0/0")
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.install.hatchway_bin()

The absolute path of this install’s `hatchway` script, for the forced command.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.install.install_schedule(\*, every=300, dry_run=False, use_whenthen=None, source='hatchway schedule', quote='', home=None, platform=None, run=<function run>, which=<function which>)

Run the snapshot every `every` seconds.

Through whenthen when it is there (`use_whenthen=None` decides; an interval under a
minute cannot be a whenthen job), else with launchd (macOS) or a systemd user timer.
`home`, `platform`, `run` and `which` are the seams a test replaces (see
[`hatchway.jobs.load_user_job()`](hatchway.jobs.html.md#hatchway.jobs.load_user_job)).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.install_skills(`*`, homes=None, force=False, dry_run=False)

Link the bundled skills (and agents, if any) into each Claude home. Idempotent;
something else already at a name is reported as `conflict` and left alone.
Rows are those of `hatchway._bundled.install_bundled()`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.install.key_line(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', binary=None)

The `authorized_keys` line that confines `public_key` to the gate.

```pycon
>>> key_line("ssh-ed25519 AAAAC3Nz hatch", agent="muse", binary="/b/hatchway")
'command="/b/hatchway gate --agent muse",restrict,from="100.64.0.0/10,fd7a:115c:a1e0::/48" ssh-ed25519 AAAAC3Nz hatch'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.install.refuse_whenthen_as_root()

As root, a `ValueError` (a refusal) unless whenthen’s store would be root’s own.

whenthen keeps its jobs under `$WHENTHEN_DATA_DIR`, else `~/.local/share/whenthen`: in
a store another user can write, they could change the command root runs. So as root,
`HOME` must be root’s home and `WHENTHEN_DATA_DIR` unset (`su` without `-`,
`sudo -E` and `env_keep` carry it). Every whenthen call hatchway makes checks this.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.resolve_from(spec)

The `from=` value a `--from` argument means: `tailnet` is the whole Tailscale range, anything else is used as given.

```pycon
>>> resolve_from("tailnet") == TAILNET_FROM
True
>>> resolve_from("100.101.102.103")
'100.101.102.103'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.revoke(agent, `*`, authorized_keys='~/.ssh/authorized_keys', dry_run=False, settings=None)

Remove every line whose forced command is the gate for `agent`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.schedule_status()

Who schedules the snapshot, and its state: the whenthen job when there is one.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.schedule_units(`*`, every=300, binary=None, platform=None, home=None)

The files that run `hatchway snapshot` every `every` seconds, for this OS (`platform`) under `home`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.install.schedule_via_whenthen(`*`, every=300, source='hatchway schedule', quote='', dry_run=False, run_once=True)

Register the snapshot as a whenthen job; take over from this package’s own OS timer.

Order: dry run, stop the old timer, add the job, run it once. If the add fails the old
timer is put back. Returns `{"scheduler": "whenthen", "job": ..., "echo": ...}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.self_test(`*`, settings=None)

Run the gate as sshd would (empty environment) on one allowed and one forbidden
request. `ok` is false if the forbidden one was allowed or the allowed one refused.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.setup(public_key, `*`, agent, every=300, skills=True, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', settings=None)

Everything a machine needs, in order, stopping before the key if the gate fails:
config, self-test, authorize, snapshot and its timer, skills. Idempotent.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.whenthen_available(`*`, python=None)

True when `python -m whenthen --help` works under the interpreter this package runs in.

whenthen is the scheduler the fleet hands its schedules to; it is never a hard dependency.
As root, a refusal first ([`refuse_whenthen_as_root()`](#hatchway.install.refuse_whenthen_as_root)).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.install.write_config(`*`, tools=('crowsnest', 'ol', 'claude', 'gh'), profile='claude-fleet', settings=None)

Write `config.toml` with `path` set to where `tools` live, unless one exists.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
