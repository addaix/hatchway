"""The pull fallback: run the profile's snapshot requests and keep their answers on disk.

Each ``[[snapshot]]`` entry of a profile names a request (``crowsnest triage``) and a
file (``triage.md``). The request goes through the same :func:`hatchway.policy.decide`
the gate uses, so a snapshot can never run anything an agent could not ask for itself.
Files are written atomically into ``<data>/out/`` with an ``index.json`` saying when
each was made and how it exited; an agent reads them with the gate's ``snapshot`` rule,
without waiting for the commands to run. ``settings.snapshot_to`` optionally copies the
folder somewhere private (a local directory, or ``host:path`` through rsync).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

from hatchway.config import Settings, load_profile, load_settings
from hatchway.gate import run_command
from hatchway.policy import Profile, decide


def _make_private_folders(folder: Path) -> None:
    """Make ``folder`` and each missing parent, every one made here ``0o700`` whatever the
    umask: as root under ``umask 0``, ``mkdir -p`` makes folders open to all, where another
    user could plant the next part as a link between two ``mkdir`` calls."""
    missing = []
    while not folder.exists() and folder != folder.parent:
        missing.append(folder)
        folder = folder.parent
    nofollow = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    for part in reversed(missing):
        # made meanwhile by another writer: left as it is (a caller writing as root into
        # a folder others can write checks the path first: jobs.refuse_steerable_path)
        with contextlib.suppress(FileExistsError):
            part.mkdir(mode=0o700)
            # mkdir's mode is masked by the umask, never widened; set it on the folder just
            # made, never through a link swapped in for it
            fd = os.open(part, nofollow)
            try:
                os.fchmod(fd, 0o700)
            finally:
                os.close(fd)


def write_atomic(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` all at once (a temporary file, then a rename), mode ``0o600``;
    the folders it makes are ``0o700``."""
    _make_private_folders(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):  # the write's own error is the one to report
            Path(tmp).unlink(missing_ok=True)  # our own temporary file, never the target
        raise


class _Ended(BaseException):
    """A signal that ends this process came while a command was running."""


@contextlib.contextmanager
def _ending_with_its_command():
    """While this lasts, a signal that ends this process ends the command it runs first.

    A command has a process group of its own (:func:`hatchway.gate.run_command`), so one sent
    to this process's group, by a scheduler's time limit or a closed terminal, does not reach
    it. A signal this process ignores (``nohup``) or handles itself is left as it is.
    """
    if threading.current_thread() is not threading.main_thread():  # signals are its alone
        yield
        return

    ended = None

    def end(signum, _frame):
        nonlocal ended
        if ended is None:  # a second one must not cut short the stopping of the command
            ended = signum
            raise _Ended

    ours = [
        n
        for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
        if signal.getsignal(n) is signal.SIG_DFL
    ]
    try:
        for n in ours:
            signal.signal(n, end)
        yield
    except _Ended:  # the command is stopped by now
        pass
    finally:
        for n in ours:
            signal.signal(n, signal.SIG_DFL)
    if ended is not None:  # as if it had not been caught: whoever sent it sees it so
        os.kill(os.getpid(), ended)
        raise _Ended


def snapshot(
    *, profile: str | Profile | None = None, settings: Settings | None = None
) -> dict:
    """Run every snapshot request once; return the index that was written."""
    settings = settings or load_settings()
    if not isinstance(profile, Profile):
        profile = load_profile(profile or settings.profile, settings=settings)
    out = settings.out_dir
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)
    index = {
        "made": datetime.now(UTC).isoformat(timespec="seconds"),
        "profile": profile.name,
        "files": {},
    }
    for entry in profile.snapshot:
        request, name = entry["request"], entry["file"]
        d = decide(
            request,
            profile,
            flags_present=settings.flags_present(),
            roots=settings.all_roots(),
        )
        if not d.allowed or d.rule.kind != "exec" or d.klass != "read":
            index["files"][name] = {
                "request": request,
                "status": None,
                "skipped": d.reason or "not a read command",
            }
            continue
        with _ending_with_its_command():
            ran = run_command(d, settings=settings)
        text = ran.out if ran.status == 0 else ran.out + ran.err
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        write_atomic(out / name, text)
        index["files"][name] = {"request": request, "status": ran.status, "made": stamp}
    # A file the profile no longer lists would be served stale forever: drop it.
    keep = set(index["files"]) | {"index.json"}
    index["pruned"] = sorted(
        p.name
        for p in out.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.name not in keep
    )
    for name in index["pruned"]:
        (out / name).unlink()
    write_atomic(out / "index.json", json.dumps(index, indent=2) + "\n")
    if settings.snapshot_to:
        index["copied_to"] = copy_out(out, settings.snapshot_to)
    return index


def copy_out(out: Path, to: str) -> str:
    """Copy the snapshot folder to a local directory or ``host:path`` (rsync over ssh)."""
    if ":" in to and not Path(to).expanduser().exists():
        subprocess.run(
            [
                "rsync",
                "-a",
                "--delete",
                "-e",
                "ssh -o BatchMode=yes",
                f"{out}/",
                to.rstrip("/") + "/",
            ],
            check=True,
            timeout=120,
        )
        return to
    dest = Path(to).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    for p in out.iterdir():
        if p.is_file() and not p.name.startswith("."):
            shutil.copy2(p, dest / p.name)
    return str(dest)
