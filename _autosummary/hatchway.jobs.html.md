# hatchway.jobs

Write a per-user launchd agent or systemd user unit and load it: the one place that does.

`hatchway.tunnel` (an ssh tunnel that must stay up) and `hatchway.install` (the snapshot
timer) each render their own unit files; loading them is the same job. Everything that touches
the system goes through the keyword arguments `platform`, `run`, `which` and `uid`,
so a test asserts on the commands and the files without a real `launchctl` or `systemctl`.

```pycon
>>> calls = []
>>> run = lambda cmd, **kw: calls.append(cmd[:3])
>>> import tempfile, pathlib
>>> d = tempfile.mkdtemp()
>>> load_user_job("job", {f"{d}/job.service": "x"}, unit="job.service", platform="linux",
...               run=run, which=lambda n: "/bin/" + n)
'systemd --user job.service'
>>> calls
[['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable']]
```

### Functions

| [`effective_uid`](#hatchway.jobs.effective_uid)()                             | This process's effective user id (-1 where there is none, as on Windows).                                                                                                                     |
|----------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`load_user_job`](#hatchway.jobs.load_user_job)(name, units, \*[, unit, ...]) | Write `units` (path -> text, each replaced atomically, mode 0600) and load the job; say how, or `None` when nothing here can.                                                                 |
| [`refuse_foreign_home`](#hatchway.jobs.refuse_foreign_home)([home, euid])           | As root, a `ValueError` (a refusal) unless `home` (default `HOME`) is root's own home.                                                                                                        |
| [`refuse_steerable_path`](#hatchway.jobs.refuse_steerable_path)(path)                 | A `ValueError` (a refusal) when a user other than root could change where a write to `path` lands.                                                                                            |
| [`refuse_steerable_units`](#hatchway.jobs.refuse_steerable_units)(paths, \*[, euid])   | As root (`euid()`, default [`effective_uid()`](#hatchway.jobs.effective_uid), is 0), [`refuse_steerable_path()`](#hatchway.jobs.refuse_steerable_path) each of `paths`. |

### hatchway.jobs.effective_uid()

This process’s effective user id (-1 where there is none, as on Windows).

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### hatchway.jobs.load_user_job(name, units, \*, unit='', restart=False, platform=None, run=<function run>, which=<function which>, uid=<built-in function getuid>, euid=None)

Write `units` (path -> text, each replaced atomically, mode 0600) and load the job; say
how, or `None` when nothing here can.

On macOS the first path is the launchd plist: any old job of that label is booted out, then
the plist is bootstrapped into `gui/<uid>`. Elsewhere, with `systemctl` on the path, the
user manager reloads and `unit` (the service or timer to start, default `<name>.service`)
is enabled; `restart=True` restarts it instead of `enable --now`, for a unit that may
already be running with the old text. Returns `launchd gui/<uid>/<name>` or
`systemd --user <unit>`; `None` (files written, nothing loaded) without launchd or systemd.

As root (`euid()`, default [`effective_uid()`](#hatchway.jobs.effective_uid), is 0), a unit is written only where no other user can steer the write
([`refuse_steerable_path()`](#hatchway.jobs.refuse_steerable_path)): `sudo` without `-H` keeps the invoker’s `HOME`, and a
link they plant there would make root overwrite its target.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.jobs.refuse_foreign_home(home=None, `*`, euid=None)

As root, a `ValueError` (a refusal) unless `home` (default `HOME`) is root’s own home.

For what runs as root from a user’s `HOME` rather than writing one file there: whenthen
keeps its store under it, so a user who owns it could change the command root runs
(`sudo` without `-H` keeps the invoker’s `HOME`).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.jobs.refuse_steerable_path(path)

A `ValueError` (a refusal) when a user other than root could change where a write to `path` lands.

Every folder from `/` down to `path`, as written and as its links resolve, and
`path` itself when it exists, must be root’s. A folder that exists may be writable by
others only with the sticky bit (which keeps them from renaming what root made there);
but the folder in which a missing part would be made must not be writable by others at
all, sticky or not, or another user could make that part first (a link, between this
check and the write).

It trusts what `lstat` reports: an access control list (macOS `chmod +a`) that lets
another user write a folder, or a FUSE mount with `allow_other` that reports uid 0, is
not seen. Run as root only on a home whose folders carry neither.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.jobs.refuse_steerable_units(paths, `*`, euid=None)

As root (`euid()`, default [`effective_uid()`](#hatchway.jobs.effective_uid), is 0), [`refuse_steerable_path()`](#hatchway.jobs.refuse_steerable_path) each of `paths`.

The one check every root write or removal of a job file goes through: the tunnel’s
install (before its dry run) and removal, the snapshot timer’s install, and
[`load_user_job()`](#hatchway.jobs.load_user_job) itself.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)
