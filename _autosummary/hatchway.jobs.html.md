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

| [`load_user_job`](#hatchway.jobs.load_user_job)(name, units, \*[, unit, ...])   | Write `units` (path -> text, each replaced atomically, mode 0600) and load the job; say how, or `None` when nothing here can.   |
|------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------|

### hatchway.jobs.load_user_job(name, units, \*, unit='', restart=False, platform=None, run=<function run>, which=<function which>, uid=<built-in function getuid>)

Write `units` (path -> text, each replaced atomically, mode 0600) and load the job; say
how, or `None` when nothing here can.

On macOS the first path is the launchd plist: any old job of that label is booted out, then
the plist is bootstrapped into `gui/<uid>`. Elsewhere, with `systemctl` on the path, the
user manager reloads and `unit` (the service or timer to start, default `<name>.service`)
is enabled; `restart=True` restarts it instead of `enable --now`, for a unit that may
already be running with the old text. Returns `launchd gui/<uid>/<name>` or
`systemd --user <unit>`; `None` (files written, nothing loaded) without launchd or systemd.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
