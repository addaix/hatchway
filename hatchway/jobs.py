"""Write a per-user launchd agent or systemd user unit and load it: the one place that does.

``hatchway.tunnel`` (an ssh tunnel that must stay up) and ``hatchway.install`` (the snapshot
timer) each render their own unit files; loading them is the same job. Everything that touches
the system goes through the keyword arguments ``platform``, ``run``, ``which`` and ``uid``,
so a test asserts on the commands and the files without a real ``launchctl`` or ``systemctl``.

>>> calls = []
>>> run = lambda cmd, **kw: calls.append(cmd[:3])
>>> import tempfile, pathlib
>>> d = tempfile.mkdtemp()
>>> load_user_job("job", {f"{d}/job.service": "x"}, unit="job.service", platform="linux",
...               run=run, which=lambda n: "/bin/" + n)
'systemd --user job.service'
>>> calls
[['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable']]
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

__all__ = ["load_user_job"]


def load_user_job(
    name: str,
    units: Mapping[str, str],
    *,
    unit: str = "",
    restart: bool = False,
    platform: str | None = None,
    run: Callable = subprocess.run,
    which: Callable = shutil.which,
    uid: Callable[[], int] = os.getuid,
) -> str | None:
    """Write ``units`` (path -> text, each replaced atomically, mode 0600) and load the job; say
    how, or ``None`` when nothing here can.

    On macOS the first path is the launchd plist: any old job of that label is booted out, then
    the plist is bootstrapped into ``gui/<uid>``. Elsewhere, with ``systemctl`` on the path, the
    user manager reloads and ``unit`` (the service or timer to start, default ``<name>.service``)
    is enabled; ``restart=True`` restarts it instead of ``enable --now``, for a unit that may
    already be running with the old text. Returns ``launchd gui/<uid>/<name>`` or
    ``systemd --user <unit>``; ``None`` (files written, nothing loaded) without launchd or systemd.
    """
    from hatchway.snapshot import write_atomic

    for path, text in units.items():
        # replaced whole: launchd or systemd reading the file mid-write never sees half a job
        # through a link to its target, as a plain write would, rather than over the link
        write_atomic(Path(path).resolve(), text)
    if (platform or sys.platform) == "darwin":
        domain = f"gui/{uid()}"
        run(["launchctl", "bootout", f"{domain}/{name}"], capture_output=True, check=False)
        run(["launchctl", "bootstrap", domain, next(iter(units))], check=True)
        return f"launchd {domain}/{name}"
    if not which("systemctl"):
        return None
    unit = unit or f"{name}.service"
    run(["systemctl", "--user", "daemon-reload"], check=True)
    if restart:  # `enable --now` would leave a running unit on its old text
        run(["systemctl", "--user", "enable", unit], check=True)
        run(["systemctl", "--user", "restart", unit], check=True)
    else:
        run(["systemctl", "--user", "enable", "--now", unit], check=True)
    return f"systemd --user {unit}"
