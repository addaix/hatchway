# hatchway.install

Putting a hatch on a machine: the `authorized_keys` line, the snapshot timer, the skills.

Every function here is idempotent, backs a file up before changing it (into
`<data>/backups/`), and has a `dry_run` that says what it would do.

### Module Attributes

| [`TAILNET_WORD`](#hatchway.install.TAILNET_WORD)         | the whole tailnet range, on purpose.                                                                                                                                                                                                                                                                                                     |
|-----------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`WHENTHEN_INTENT`](#hatchway.install.WHENTHEN_INTENT)      | the key of the intent the job runs (data/intents/hatchway-snapshot.json)                                                                                                                                                                                                                                                                 |
| [`ROOT_PATH`](#hatchway.install.ROOT_PATH)            | the folders on `PATH` for whenthen run as root, after root's own `~/.local/bin`, each kept only when no user other than root can write it ([`root_only_folder()`](#hatchway.install.root_only_folder); Homebrew's `/usr/local/bin` on an Intel Mac is its admin user's), so the job whenthen saves never runs a planted command |
| [`ROOT_HARMLESS_PYTHON`](#hatchway.install.ROOT_HARMLESS_PYTHON) | as root every other `PYTHON*` one is refused (`PYTHONPYCACHEPREFIX` serves a planted `.pyc`, `PYTHONWARNINGS` and `PYTHONBREAKPOINT` import a module they name)                                                                                                                                                                          |
| [`ROOT_REFUSED`](#hatchway.install.ROOT_REFUSED)         | as root, a variable that moves a folder hatchway or whenthen reads or writes, or that shapes this interpreter (its import path, what it imports), is refused                                                                                                                                                                             |
| [`ROOT_KEPT`](#hatchway.install.ROOT_KEPT)            | they move no folder (whenthen's task variables, the reader's time zone, the connector's OAuth app, the ssh agent's socket when it is root's own ([`root_env()`](#hatchway.install.root_env)), the terminal, a proxy: TLS is still checked against root's CAs)                                                           |
| [`ROOT_RUNTIME_DIR`](#hatchway.install.ROOT_RUNTIME_DIR)     | root's own runtime folder (systemd-logind's, root's alone)                                                                                                                                                                                                                                                                               |
| [`ROOT_OWNERS`](#hatchway.install.ROOT_OWNERS)          | root alone (a test stands in for root with its own)                                                                                                                                                                                                                                                                                      |

### Functions

| [`authorize`](#hatchway.install.authorize)(public_key, \*, agent[, profile, ...])   | Add (or confirm) the gate's line for `public_key`, keeping every other line.                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `backup`(path, \*, settings)                                                                        |                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`check_keys`](#hatchway.install.check_keys)([authorized_keys])                      | The gate's lines in `authorized_keys` whose `from=` admits more than one machine.                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| [`foreign_python_code`](#hatchway.install.foreign_python_code)(\*[, executable, prefix, ...]) | What another user could change of the Python this process is, and so of what root runs when it runs `sys.executable` (#162):                                                                                                                                                                                                                                                                                                                                                                                                        |
| [`from_warning`](#hatchway.install.from_warning)(from_)                                | Why a `from=` value is wider than one machine, or `""` when it is not.                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| [`has_acl`](#hatchway.install.has_acl)(path, \*[, follow])                        | Whether `path` carries an access list that may let another user write it beyond its mode bits (#162).                                                                                                                                                                                                                                                                                                                                                                                                                               |
| [`hatchway_bin`](#hatchway.install.hatchway_bin)(\*[, euid])                           | The absolute path of this install's `hatchway` script, for the forced command.                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| [`install_schedule`](#hatchway.install.install_schedule)(\*[, every, dry_run, ...])        | Run the snapshot every `every` seconds.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| [`install_skills`](#hatchway.install.install_skills)(\*[, homes, force, dry_run])        | Link the bundled skills (and agents, if any) into each Claude home.                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| [`key_line`](#hatchway.install.key_line)(public_key, \*, agent[, profile, ...])    | The `authorized_keys` line that confines `public_key` to the gate.                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [`only_root_writes`](#hatchway.install.only_root_writes)(folder)                           | `folder` resolved, when only root can change what is in it, else `None`: it and every folder above it belong to root, and none is writable by others (a folder above may be, when it is sticky, as `/tmp`: no one else can move what root put there).                                                                                                                                                                                                                                                                               |
| [`python_command`](#hatchway.install.python_command)(\*[, euid])                         | How hatchway starts another Python of this interpreter: `-P` (never the current folder on `sys.path`), and as root also `-E`, and `-s` when this process has no user site: the check of what root's Python imports ([`foreign_python_code()`](#hatchway.install.foreign_python_code)) cannot see a `PYTHONPATH` this process ignored (`-I`), nor what an editable install in a user site it did not read would import, and a child would use both (#167).                                                                     |
| [`python_start_files`](#hatchway.install.python_start_files)([folders])                      | What decides, besides `sys.path` itself, where a new Python of this interpreter imports from: its venv's `pyvenv.cfg`, each `.pth` file of its site folders, and each module such a file imports from that folder (an editable install's finder holds the map to its checkout), with their bytes (`None`: not there).                                                                                                                                                                                                               |
| [`refuse_foreign_environment`](#hatchway.install.refuse_foreign_environment)(\*[, euid])             | As root, a `ValueError` (a refusal) when the environment may be another user's.                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`refuse_foreign_python`](#hatchway.install.refuse_foreign_python)(\*[, euid, packages, ...])   | As root, a `RootRefusal` when another user could change the Python that root runs ([`foreign_python_code()`](#hatchway.install.foreign_python_code), given `given`); nothing as anyone else.                                                                                                                                                                                                                                                                                                                                  |
| [`refuse_whenthen_as_root`](#hatchway.install.refuse_whenthen_as_root)()                          | As root, a `ValueError` (a refusal) unless whenthen's store would be root's own.                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| [`resolve_from`](#hatchway.install.resolve_from)(spec)                                 | The `from=` value a `--from` argument means: `tailnet` is the whole Tailscale range, anything else is used as given.                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`revoke`](#hatchway.install.revoke)(agent, \*[, authorized_keys, dry_run, ...]) | Remove every line whose forced command is the gate for `agent`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`root_env`](#hatchway.install.root_env)(\*[, with_python, keep])                  | Root's own minimal environment: root's `HOME` (from the password database), a `PATH` of root's `~/.local/bin` and [`ROOT_PATH`](#hatchway.install.ROOT_PATH) (with `with_python`, the folder of this interpreter first, so its own scripts are found, when only root can write it: [`only_root_writes()`](#hatchway.install.only_root_writes)), root's runtime folder when there is one, a fixed locale, and each variable named in `keep` that is set (`SSH_AUTH_SOCK` only when it is root's own agent). |
| [`root_environment`](#hatchway.install.root_environment)(\*[, euid])                       | As root, refuse another user's environment ([`refuse_foreign_environment()`](#hatchway.install.refuse_foreign_environment)), then make this process's environment root's own ([`root_env()`](#hatchway.install.root_env)): every later reader of `PATH`, `XDG_*` or `CLAUDE_CONFIG_DIR` (the config's tool folders, the commands the snapshot runs, `systemctl`, the Claude homes skills are linked into) sees root's.                                                                                              |
| [`root_only_folder`](#hatchway.install.root_only_folder)(folder)                           | Whether only root can change what `folder`, as written, names: every link met on the way sits in a folder only root changes (`_links_only_root_changes()`), and when it is there [`only_root_writes()`](#hatchway.install.only_root_writes) passes for it; when it is not (a dangling link is refused), only root can make it (its nearest folder that is there passes).                                                                                                                                                   |
| [`roots_own_agent`](#hatchway.install.roots_own_agent)(sock)                              | The path of the ssh agent at `sock`, resolved, when it is root's own, else `None`: an absolute path whose folder only root can change ([`only_root_writes()`](#hatchway.install.only_root_writes), every folder above it and the links on the way resolved), and the socket in it root's (not a link): a root-owned socket, which this takes for root's agent.                                                                                                                                                             |
| [`schedule_status`](#hatchway.install.schedule_status)()                                  | Who schedules the snapshot, and its state: the whenthen job when there is one.                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| [`schedule_units`](#hatchway.install.schedule_units)(\*[, every, binary, platform, ...]) | The files that run `hatchway snapshot` every `every` seconds, for this OS (`platform`) under `home`.                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`schedule_via_whenthen`](#hatchway.install.schedule_via_whenthen)(\*[, every, source, ...])    | Register the snapshot as a whenthen job; take over from this package's own OS timer.                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`self_test`](#hatchway.install.self_test)(\*[, settings])                          | Run the gate as sshd would (empty environment) on one allowed and one forbidden request.                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| [`setup`](#hatchway.install.setup)(public_key, \*, agent[, every, skills, ...]) | Everything a machine needs, in order, stopping before the key if the gate fails: config, self-test, authorize, snapshot and its timer, skills.                                                                                                                                                                                                                                                                                                                                                                                      |
| [`whenthen_available`](#hatchway.install.whenthen_available)(\*[, python])                   | True when `python -m whenthen --help` works under the interpreter this package runs in.                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| [`whenthen_env`](#hatchway.install.whenthen_env)(\*[, euid])                           | The environment whenthen runs in: the caller's (`None`), but as root [`root_env()`](#hatchway.install.root_env).                                                                                                                                                                                                                                                                                                                                                                                                   |
| [`write_config`](#hatchway.install.write_config)(\*[, tools, profile, settings])       | Write `config.toml` with `path` set to where `tools` live, unless one exists.                                                                                                                                                                                                                                                                                                                                                                                                                                                       |

### Classes

| [`CleanCheck`](#hatchway.install.CleanCheck)()   | The last check of root's Python that found nothing, kept by a process that lives on and given to [`refuse_foreign_python()`](#hatchway.install.refuse_foreign_python) at each call: for the same question (`asked`), it stands exactly as long as nothing it rested on has moved (`_Seen`).   |
|-----------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|

### *class* hatchway.install.CleanCheck

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The last check of root’s Python that found nothing, kept by a process that lives on and
given to [`refuse_foreign_python()`](#hatchway.install.refuse_foreign_python) at each call: for the same question (`asked`), it
stands exactly as long as nothing it rested on has moved (`_Seen`). One that was
refused, or that noted nothing, never stands.

### hatchway.install.ROOT_HARMLESS_PYTHON *= ('PYTHONUNBUFFERED', 'PYTHONIOENCODING', 'PYTHONDONTWRITEBYTECODE', 'PYTHONUTF8', 'PYTHONHASHSEED', 'PYTHONSAFEPATH', 'PYTHONNOUSERSITE', 'PYTHON_COLORS', 'PYTHON_GIL', 'PYTHON_CPU_COUNT', 'PYTHONFAULTHANDLER', 'PYTHONNODEBUGRANGES', 'PYTHONINTMAXSTRDIGITS', 'PYTHONWARNDEFAULTENCODING', 'PYTHONCOERCECLOCALE', 'PYTHON_BASIC_REPL')*

as root every other
`PYTHON*` one is refused (`PYTHONPYCACHEPREFIX` serves a planted `.pyc`,
`PYTHONWARNINGS` and `PYTHONBREAKPOINT` import a module they name)

* **Type:**
  the interpreter’s variables that move no folder and import nothing

### hatchway.install.ROOT_KEPT *= ('WHENTHEN_FIRE', 'WHENTHEN_JOB', 'WHENTHEN_OCCURRENCE', 'HATCHWAY_TZ', 'HATCHWAY_OAUTH_CLIENT_ID', 'HATCHWAY_OAUTH_CLIENT_SECRET', 'SSH_AUTH_SOCK', 'TERM', 'http_proxy', 'https_proxy', 'no_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY')*

they move
no folder (whenthen’s task variables, the reader’s time zone, the connector’s OAuth app,
the ssh agent’s socket when it is root’s own ([`root_env()`](#hatchway.install.root_env)), the terminal, a proxy:
TLS is still checked against root’s CAs)

* **Type:**
  as root, these are kept when the rest of the caller’s environment is dropped

### hatchway.install.ROOT_OWNERS *= frozenset({0})*

root alone (a test stands in for root with its own)

* **Type:**
  the owners whose files root may trust

### hatchway.install.ROOT_PATH *= ('/usr/local/sbin', '/usr/local/bin', '/usr/sbin', '/usr/bin', '/sbin', '/bin')*

the folders on `PATH` for whenthen run as root, after root’s own `~/.local/bin`, each
kept only when no user other than root can write it ([`root_only_folder()`](#hatchway.install.root_only_folder); Homebrew’s
`/usr/local/bin` on an Intel Mac is its admin user’s), so the job whenthen saves never
runs a planted command

### hatchway.install.ROOT_REFUSED *= re.compile('(HATCHWAY|WHENTHEN)_\\\\w\*(DIR|HOME|PATH|FILE)|(?!(?:PYTHONUNBUFFERED|PYTHONIOENCODING|PYTHONDONTWRITEBYTECODE|PYTHONUTF8|PYTHONHASHSEED|PYTHONSAFEPATH|PYTHONNOUSERSITE|PYTHON_COLORS|PYTHON_GIL|PYTHON_)*

as root, a variable that moves a folder hatchway or whenthen reads or writes, or that
shapes this interpreter (its import path, what it imports), is refused

### hatchway.install.ROOT_RUNTIME_DIR *= '/run/user/0'*

root’s own runtime folder (systemd-logind’s, root’s alone)

### hatchway.install.TAILNET_WORD *= 'tailnet'*

the whole tailnet range, on purpose.

* **Type:**
  What `--from` may say instead of an address list

### hatchway.install.WHENTHEN_INTENT *= 'hatchway-snapshot'*

the key of the intent the job runs (data/intents/hatchway-snapshot.json)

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

### hatchway.install.foreign_python_code(`*`, executable=None, prefix=None, path=None, modules=None, packages=('hatchway',), user_site=None, standard=None, finders=None, seen=None)

What another user could change of the Python this process is, and so of what root
runs when it runs `sys.executable` (#162):

- the interpreter (a script is refused, as `_roots_own_script()` refuses one) and its
  venv’s `pyvenv.cfg`, its `home`, and every place Python looks for its own library
  in, from `home` and from the interpreter (`_library_places()`);
- for this process’s own interpreter, its shared library, and the same places from there
  (`_shared_libraries()`);
- every entry of `sys.path` and every site-packages folder, there or not yet (only root
  may be able to make one): the interpreter’s own library and site-packages folders one level deep (an installer
  writes their files as root), of any other entry (a checkout a `.pth` line
  adds) and of what a link there names, all that can be imported from it
  (`_importable()`), every file and folder below;
- every folder a `.pth` file names, there or not: `site` leaves a missing one off
  `sys.path`, and whoever can make it runs code in the next Python (#167);
- the user site (`~/.local/lib/pythonX.Y/site-packages`), there or not, on or off here,
  except in a venv that never reads one (`_user_site()`);
- every module already imported: its file, and its `.pyc` or the `__pycache__` it
  would go in;
- every place an editable install sends imports (`_editable_targets()`), and where
  `packages` are imported from, every file and folder below;
- an import finder there from the start whose targets it cannot read
  (`_unknown_finders()`): named, and `packages` are then not looked up, since asking
  such a finder can run its code.

Not covered: below an entry of the interpreter’s own library and site-packages (the
standard library’s sub-packages, a dependency’s own files), for a module neither imported
yet nor in `packages`: they are taken to be root’s, as an installer run as root writes
its own copies (one told to link them from a cache, as uv’s `--link-mode hardlink`
does, needs a cache only root can write); and a
missing folder that an `import` line of a `.pth` file would add; and, in a process
started without the user site, what an `import` line there would add to a script’s own
Python (one hatchway starts is started without it too). Each argument left
out is this process’s own; `user_site=""` leaves the user site out, `modules=()` the
imported modules. `seen` is given to note what the answer rests on (`_Seen`).

```pycon
>>> foreign_python_code(executable="relative/python", prefix="none", path=[], modules=[],
...                     packages=[], user_site="", standard=[], finders=[])
['the interpreter relative/python']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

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

### hatchway.install.has_acl(path, `*`, follow=False)

Whether `path` carries an access list that may let another user write it beyond
its mode bits (#162). On macOS, any ACL counts. On Linux a POSIX ACL’s grants show in
the group bits through its mask, which the mode check reads, so there is nothing more.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.install.hatchway_bin(`*`, euid=None)

The absolute path of this install’s `hatchway` script, for the forced command.

As root, the forced command, the schedule and the connector’s service run it as root, so
only a script no one else can change is given (#154, `_roots_own_script()`), by its
resolved path, so a link re-pointed later changes nothing. Else a `RootRefusal`.
It must run this process’s own venv’s Python, whose imports are checked too
([`refuse_foreign_python()`](#hatchway.install.refuse_foreign_python)): another venv’s imports cannot be told from its files
without running it (#166 review), so a script run by another Python is passed over.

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

### hatchway.install.only_root_writes(folder)

`folder` resolved, when only root can change what is in it, else `None`: it and
every folder above it belong to root, and none is writable by others (a folder above
may be, when it is sticky, as `/tmp`: no one else can move what root put there).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.python_command(`*`, euid=None)

How hatchway starts another Python of this interpreter: `-P` (never the current
folder on `sys.path`), and as root also `-E`, and `-s` when this process has no user
site: the check of what root’s Python imports ([`foreign_python_code()`](#hatchway.install.foreign_python_code)) cannot see a
`PYTHONPATH` this process ignored (`-I`), nor what an editable install in a user site
it did not read would import, and a child would use both (#167).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.install.python_start_files(folders=None)

What decides, besides `sys.path` itself, where a new Python of this interpreter
imports from: its venv’s `pyvenv.cfg`, each `.pth` file of its site folders, and each
module such a file imports from that folder (an editable install’s finder holds the map to
its checkout), with their bytes (`None`: not there). A process that lives on compares
it with what it was when it was checked ([`refuse_foreign_python()`](#hatchway.install.refuse_foreign_python), `since`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`bytes`](https://docs.python.org/3/builtins/stdtypes.html#bytes) | [`None`](https://docs.python.org/3/builtins/constants.html#None)]

### hatchway.install.refuse_foreign_environment(`*`, euid=None)

As root, a `ValueError` (a refusal) when the environment may be another user’s.

`HOME` must be root’s home exactly as written (`sudo` without `-H` keeps the
invoker’s; a link to root’s home could be re-pointed after this check), and no variable
[`ROOT_REFUSED`](#hatchway.install.ROOT_REFUSED) matches may be set (a `HATCHWAY_*` or `WHENTHEN_*` folder, or
a `PYTHON*` variable but [`ROOT_HARMLESS_PYTHON`](#hatchway.install.ROOT_HARMLESS_PYTHON)). Other variables (`PATH`,
`XDG_*`, `CLAUDE_CONFIG_DIR`, which `su` without `-` keeps) are not refused
here: [`root_environment()`](#hatchway.install.root_environment) drops them.

What this cannot do: by the time it runs, the interpreter has already started with
`PYTHONPATH`, `PYTHONHOME` and the like, and imported the standard library through
them. The refusal stops what would follow, not what already ran. The defence is an
environment reset before Python starts: `sudo` (whose `env_reset` drops them,
without `-E` or an `env_keep` for them) or `su -`.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.refuse_foreign_python(`*`, euid=None, packages=('hatchway',), found=None, since=None, clean=None, \*\*given)

As root, a `RootRefusal` when another user could change the Python that root
runs ([`foreign_python_code()`](#hatchway.install.foreign_python_code), given `given`); nothing as anyone else.

A process that lives on gives `since`, the [`python_start_files()`](#hatchway.install.python_start_files) of its first
check: its own `sys.path` and finders are those it started with, and a Python it starts
after an install reads the new ones, so a change there is refused (#167). It gives
`clean` too: a check that found nothing is not done again for the same question while
nothing it rested on has moved, and any change, by whoever, brings the full check back.
`clean` needs `since`, where what the start files say is compared, and `modules=()`:
the modules a living process has imported, and what they hold, change in its memory, where
no note is taken.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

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

### hatchway.install.root_env(`*`, with_python=False, keep=())

Root’s own minimal environment: root’s `HOME` (from the password database), a
`PATH` of root’s `~/.local/bin` and [`ROOT_PATH`](#hatchway.install.ROOT_PATH) (with `with_python`, the
folder of this interpreter first, so its own scripts are found, when only root can
write it: [`only_root_writes()`](#hatchway.install.only_root_writes)), root’s runtime folder when there is one, a fixed
locale, and each variable named in `keep` that is set (`SSH_AUTH_SOCK` only when
it is root’s own agent).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.install.root_environment(`*`, euid=None)

As root, refuse another user’s environment ([`refuse_foreign_environment()`](#hatchway.install.refuse_foreign_environment)), then
make this process’s environment root’s own ([`root_env()`](#hatchway.install.root_env)): every later reader of
`PATH`, `XDG_*` or `CLAUDE_CONFIG_DIR` (the config’s tool folders, the commands the
snapshot runs, `systemctl`, the Claude homes skills are linked into) sees root’s.

Called by the CLI before any command that writes or runs something, and by
[`setup()`](#hatchway.install.setup); a library caller of the others runs it first itself. A plain user’s
environment is left alone.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.root_only_folder(folder)

Whether only root can change what `folder`, as written, names: every link met on
the way sits in a folder only root changes (`_links_only_root_changes()`), and when
it is there [`only_root_writes()`](#hatchway.install.only_root_writes) passes for it; when it is not (a dangling link is
refused), only root can make it (its nearest folder that is there passes). A folder kept
on root’s `PATH`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.install.roots_own_agent(sock)

The path of the ssh agent at `sock`, resolved, when it is root’s own, else `None`:
an absolute path whose folder only root can change ([`only_root_writes()`](#hatchway.install.only_root_writes), every
folder above it and the links on the way resolved), and the socket in it root’s (not a
link): a root-owned socket, which this takes for root’s agent. Root’s ssh adds root’s
key to the agent it finds (`AddKeysToAgent`): never to another user’s. The resolved
path is what is kept, so a link on the way that is re-pointed later changes nothing
(a resolved path too long for a socket, about 104 bytes, makes the agent unusable).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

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
A dry run writes nothing: when whenthen does not know the snapshot’s intent yet, it says
the real run adds it first, and stops there (the job’s own dry run needs the intent).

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

### hatchway.install.whenthen_env(`*`, euid=None)

The environment whenthen runs in: the caller’s (`None`), but as root [`root_env()`](#hatchway.install.root_env).

whenthen saves the `PATH` it runs with into the job, and reads `XDG_*` for its
systemd clock folder: as root, neither may be another user’s.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.write_config(`*`, tools=('crowsnest', 'ol', 'claude', 'gh'), profile='claude-fleet', settings=None)

Write `config.toml` with `path` set to where `tools` live, unless one exists.
One that cannot be written is a [`UnitNotWritten`](hatchway.config.html.md#hatchway.config.UnitNotWritten), and none is left.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
