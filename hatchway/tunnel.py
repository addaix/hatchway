"""Keep a reverse tunnel up, so a server can reach this machine's gate through loopback.

A machine with no inbound route (a laptop behind NAT, a server that is not on the tailnet)
opens ``ssh -N -R 127.0.0.1:PORT:127.0.0.1:22 SERVER`` and keeps it up; the server's MCP
transport (:mod:`hatchway.mcp`, ``ssh_runner``) then reaches this machine's sshd, and so
its gate, at ``127.0.0.1:PORT`` on the server. This module renders and installs that job as
a launchd agent (macOS) or a systemd user unit (Linux), the way ``hatchway schedule`` does
for the snapshot, and reports whether the far end is listening.

Security: the far end binds loopback only (never ``GatewayPorts``); what can be done through
the tunnel is still only what the confined key's forced command allows, and the key line
should carry ``from="127.0.0.1,::1"`` (``hatchway authorize --from 127.0.0.1,::1``), since
that is where a connection through the tunnel appears to come from.

Every function that touches the system takes ``run`` (default ``subprocess.run``), ``home``
and ``platform``, so tests assert on the rendered text and the commands without loading a job.

>>> "-R 127.0.0.1:2222:127.0.0.1:22" in " ".join(tunnel_argv("host", 2222))
True
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

__all__ = ["install_tunnel", "remove_tunnel", "tunnel_argv", "tunnel_status", "tunnel_units"]

LABEL_PREFIX = "io.github.hatchway.tunnel"
DFLT_LOCAL_PORT = 22
#: A server is a host name or ``user@host`` (or an ssh alias): never something ssh would read as an option.
_SERVER_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._@:-]{0,254}")
SSH_OPTIONS = (
    "-N",
    "-o", "BatchMode=yes",
    "-o", "ExitOnForwardFailure=yes",
    "-o", "ServerAliveInterval=30",
    "-o", "ServerAliveCountMax=3",
)  # fmt: skip
THROTTLE_S = 30


def _check(server: str, port: int, local_port: int) -> None:
    if not _SERVER_RE.fullmatch(server or ""):
        raise ValueError(f"{server!r} is not a server name or user@host (it may not start with '-')")
    for what, value in (("port", port), ("local port", local_port)):
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535:
            raise ValueError(f"{what} {value!r} is not 1-65535")


def label(port: int) -> str:
    """The launchd label (and systemd unit stem) of the tunnel that listens on ``port``."""
    return f"{LABEL_PREFIX}-{port}"


def tunnel_argv(
    server: str, port: int, *, local_port: int = DFLT_LOCAL_PORT, ssh: str = "/usr/bin/ssh"
) -> list[str]:
    """The ssh command that holds the tunnel: loopback on both ends."""
    _check(server, port, local_port)
    return [ssh, *SSH_OPTIONS, "-R", f"127.0.0.1:{port}:127.0.0.1:{local_port}", server]


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tunnel_units(
    server: str,
    port: int,
    *,
    local_port: int = DFLT_LOCAL_PORT,
    ssh: str = "/usr/bin/ssh",
    home: str | Path | None = None,
    platform: str | None = None,
) -> dict[str, str]:
    """``{path: text}`` of the launchd plist (macOS) or the systemd user unit (elsewhere)."""
    argv = tunnel_argv(server, port, local_port=local_port, ssh=ssh)
    home = Path(home).expanduser() if home else Path.home()
    name = label(port)
    if (platform or sys.platform) == "darwin":
        args = "".join(f"<string>{_xml(a)}</string>" for a in argv)
        plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{name}</string>
  <key>ProgramArguments</key><array>{args}</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>{THROTTLE_S}</integer>
</dict></plist>
"""
        return {str(home / "Library" / "LaunchAgents" / f"{name}.plist"): plist}
    exec_start = " ".join(_quote_systemd(a) for a in argv)
    unit = f"""[Unit]
Description=hatchway reverse tunnel to {server} (far end 127.0.0.1:{port})
After=network-online.target
Wants=network-online.target

[Service]
ExecStart={exec_start}
Restart=always
RestartSec={THROTTLE_S}

[Install]
WantedBy=default.target
"""
    return {str(home / ".config" / "systemd" / "user" / f"{name}.service"): unit}


def _quote_systemd(arg: str) -> str:
    return f'"{arg}"' if re.search(r"[\s\"'\\$%]", arg) else arg.replace("%", "%%")


def _uid() -> int:
    return os.getuid()


def install_tunnel(
    server: str,
    port: int,
    *,
    local_port: int = DFLT_LOCAL_PORT,
    dry_run: bool = False,
    home: str | Path | None = None,
    platform: str | None = None,
    run: Callable = subprocess.run,
    ssh: str | None = None,
    which: Callable = shutil.which,
) -> dict:
    """Write the job and load it. ``dry_run`` returns the files and their text and touches nothing."""
    plat = platform or sys.platform
    units = tunnel_units(
        server, port, local_port=local_port, home=home, platform=plat, ssh=ssh or which("ssh") or "/usr/bin/ssh"
    )
    if dry_run:
        return {"dry_run": True, "files": units}
    for path, text in units.items():
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    name = label(port)
    if plat == "darwin":
        path = next(iter(units))
        run(["launchctl", "bootout", f"gui/{_uid()}/{name}"], capture_output=True, check=False)
        run(["launchctl", "bootstrap", f"gui/{_uid()}", path], check=True)
        loaded = f"launchd gui/{_uid()}/{name}"
    elif which("systemctl"):
        run(["systemctl", "--user", "daemon-reload"], check=True)
        run(["systemctl", "--user", "enable", "--now", f"{name}.service"], check=True)
        loaded = f"systemd --user {name}.service"
    else:
        loaded = "no launchd or systemd: run the ssh command yourself or from a supervisor"
    return {"files": list(units), "loaded": loaded}


def remove_tunnel(
    port: int,
    *,
    dry_run: bool = False,
    home: str | Path | None = None,
    platform: str | None = None,
    run: Callable = subprocess.run,
) -> dict:
    """Stop and delete the job that listens on ``port``."""
    plat = platform or sys.platform
    units = tunnel_units("placeholder", port, home=home, platform=plat)
    present = [p for p in units if Path(p).exists()]
    if dry_run:
        return {"dry_run": True, "would_remove": present}
    name = label(port)
    if plat == "darwin":
        run(["launchctl", "bootout", f"gui/{_uid()}/{name}"], capture_output=True, check=False)
    else:
        run(["systemctl", "--user", "disable", "--now", f"{name}.service"], capture_output=True, check=False)
    for path in present:
        Path(path).unlink()
    return {"removed": present}


def tunnel_status(
    server: str,
    port: int,
    *,
    home: str | Path | None = None,
    platform: str | None = None,
    run: Callable = subprocess.run,
    timeout: int = 20,
) -> dict:
    """Whether the job is installed here and whether the far end is listening on ``server``.

    The far end is probed over ssh (``nc -z 127.0.0.1 PORT`` on the server, batch mode): the
    tunnel being up and something accepting on its loopback port are one fact.
    """
    _check(server, port, DFLT_LOCAL_PORT)
    plat = platform or sys.platform
    installed = [p for p in tunnel_units(server, port, home=home, platform=plat) if Path(p).exists()]
    probe = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={timeout}", server, f"nc -z 127.0.0.1 {port}"]
    try:
        listening = run(probe, capture_output=True, timeout=timeout + 10, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        listening = False
    return {"installed": bool(installed), "files": installed, "listening": listening, "server": server, "port": port}
