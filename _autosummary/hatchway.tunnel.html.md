# hatchway.tunnel

Keep a reverse tunnel up, so a server can reach this machine’s gate through loopback.

A machine with no inbound route (a laptop behind NAT, a server that is not on the tailnet)
opens `ssh -N -R 127.0.0.1:PORT:127.0.0.1:22 SERVER` and keeps it up; the server’s MCP
transport ([`hatchway.mcp`](hatchway.mcp.html.md#module-hatchway.mcp), `ssh_runner`) then reaches this machine’s sshd, and so
its gate, at `127.0.0.1:PORT` on the server. This module renders and installs that job as
a launchd agent (macOS) or a systemd user unit (Linux), the way `hatchway schedule` does
for the snapshot, and reports whether the far end is listening.

Anyone who can log in on the server can reach this machine’s whole sshd through that port, so
the protection is the confined key (forced command, `restrict`), not the port. The far end asks for loopback only; a server whose sshd says `GatewayPorts yes` binds every address anyway, which `tunnel_status` reports as `exposed`. What can be done through
the tunnel is still only what the confined key’s forced command allows, and the key line
should carry `from="127.0.0.1,::1"` (`hatchway authorize --from 127.0.0.1,::1`), since
that is where a connection through the tunnel appears to come from.

Every function that touches the system takes `run` (default `subprocess.run`), `home`
and `platform`, so tests assert on the rendered text and the commands without loading a job.

```pycon
>>> "-R 127.0.0.1:2222:127.0.0.1:22" in " ".join(tunnel_argv("host", 2222))
True
```

### Functions

| [`install_tunnel`](#hatchway.tunnel.install_tunnel)(server, port, \*[, ...])           | Write the job and load it.                                                                            |
|----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------|
| [`remove_tunnel`](#hatchway.tunnel.remove_tunnel)(server, port, \*[, dry_run, ...])   | Stop and delete the job that listens on `port` (and free a shared master's forward).                  |
| [`tunnel_argv`](#hatchway.tunnel.tunnel_argv)(server, port, \*[, local_port, ssh])  | The ssh command that holds the tunnel: loopback on both ends.                                         |
| [`tunnel_status`](#hatchway.tunnel.tunnel_status)(server, port, \*[, home, ...])      | Whether the job is installed here and whether the far end is listening on `server` (`None`: unknown). |
| [`tunnel_units`](#hatchway.tunnel.tunnel_units)(server, port, \*[, local_port, ...]) | `{path: text}` of the launchd plist (macOS) or the systemd user unit (elsewhere).                     |

### hatchway.tunnel.install_tunnel(server, port, \*, local_port=22, dry_run=False, home=None, platform=None, run=<function run>, ssh=None, which=<function which>)

Write the job and load it. `dry_run` returns the files and their text and touches nothing.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.tunnel.remove_tunnel(server, port, \*, dry_run=False, home=None, platform=None, run=<function run>, local_port=22, ssh=None, which=<function which>)

Stop and delete the job that listens on `port` (and free a shared master’s forward).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.tunnel.tunnel_argv(server, port, `*`, local_port=22, ssh='/usr/bin/ssh')

The ssh command that holds the tunnel: loopback on both ends.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.tunnel.tunnel_status(server, port, \*, home=None, platform=None, run=<function run>, timeout=20, ssh=None, which=<function which>)

Whether the job is installed here and whether the far end is listening on `server` (`None`: unknown).

One ssh login (batch mode) asks the server both questions, so a name that resolves to
several machines cannot answer them from two: `nc -z 127.0.0.1 PORT` (the tunnel being up
and something accepting on its loopback port are one fact), then its listening sockets
(`ss`, else `netstat`), which say where the port is bound: `exposed` is True beyond
loopback, `None` when they could not be read (unknown, never safe). Without `nc` there
the sockets also say whether it listens; with neither, `listening` is `None`.

The ssh configuration is read again (the job reads `~/.ssh/config` on each restart, so a
forward added since the install shows up only now): `config_forwards` lists what it adds,
and `config_error` says why it could not be read. It is read here, in this shell’s
environment: a `Match exec` that tests differently under launchd or systemd is not seen.

Only the far probe’s own output between its marks counts: `listening` is the line just
before the last begin mark, and the socket listing is what lies between the begin and the
end mark, and the marks carry a token made for this probe, so nothing printed before the
command ran (a login banner, even one ending in the listening line) can forge them (#118).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.tunnel.tunnel_units(server, port, `*`, local_port=22, ssh='/usr/bin/ssh', home=None, platform=None)

`{path: text}` of the launchd plist (macOS) or the systemd user unit (elsewhere).

The ssh must be an absolute, normalized path (no `..`, `.` or `//`), with no
control character or byte that is not UTF-8. For systemd, which reads the path itself,
also no `$`, backslash, quote or glob character; launchd runs `ProgramArguments`
with no shell, so on macOS those are written as they are.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
