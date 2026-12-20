"""``load_user_job``: one loader for the tunnel and the snapshot timer, tested with no real launchctl or systemctl."""

from pathlib import Path

import pytest

from hatchway import install, jobs
from hatchway.jobs import load_user_job


class FakeRun:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))


def _which(found=True):
    return lambda name: f"/usr/bin/{name}" if found else None


def test_macos_boots_out_then_bootstraps_the_first_file(tmp_path):
    run = FakeRun()
    plist = str(tmp_path / "a" / "x.plist")
    out = load_user_job(
        "x", {plist: "<p/>"}, platform="darwin", run=run, which=_which(), uid=lambda: 501
    )
    assert out == "launchd gui/501/x" and Path(plist).read_text() == "<p/>"
    assert [c[0] for c in run.calls] == [
        ["launchctl", "bootout", "gui/501/x"],
        ["launchctl", "bootstrap", "gui/501", plist],
    ]
    assert run.calls[0][1]["check"] is False and run.calls[1][1]["check"] is True


def test_systemd_enables_and_starts_the_named_unit(tmp_path):
    run = FakeRun()
    files = {str(tmp_path / "x.service"): "s", str(tmp_path / "x.timer"): "t"}
    out = load_user_job("x", files, unit="x.timer", platform="linux", run=run, which=_which())
    assert out == "systemd --user x.timer"
    assert [c[0][2:] for c in run.calls] == [["daemon-reload"], ["enable", "--now", "x.timer"]]
    assert all(Path(p).is_file() for p in files)


def test_restart_replaces_enable_now_so_a_changed_unit_takes_effect(tmp_path):
    run = FakeRun()
    load_user_job(
        "x",
        {str(tmp_path / "x.service"): "s"},
        restart=True,
        platform="linux",
        run=run,
        which=_which(),
    )
    assert [c[0][2:] for c in run.calls] == [
        ["daemon-reload"],
        ["enable", "x.service"],  # the unit defaults to <name>.service
        ["restart", "x.service"],
    ]


def test_without_systemctl_the_files_are_written_and_nothing_runs(tmp_path):
    run = FakeRun()
    path = tmp_path / "x.service"
    assert (
        load_user_job("x", {str(path): "s"}, platform="linux", run=run, which=_which(False))
        is None
    )
    assert path.is_file() and not run.calls


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_install_schedule_uses_the_seams(tmp_path, platform):
    run = FakeRun()
    res = install.install_schedule(
        every=300,
        use_whenthen=False,
        home=tmp_path,
        platform=platform,
        run=run,
        which=_which(),
    )
    assert all(Path(f).is_file() and str(tmp_path) in f for f in res["files"])
    verbs = [c[0][0:3] for c in run.calls]
    if platform == "darwin":
        assert res["loaded"].startswith("launchd gui/") and res["loaded"].endswith(
            install.LAUNCHD_LABEL
        )
        assert verbs[0][1] == "bootout" and verbs[1][1] == "bootstrap"
    else:
        assert res["loaded"] == "systemd --user hatchway-snapshot.timer"
        assert run.calls[-1][0][-2:] == ["--now", "hatchway-snapshot.timer"]


def test_install_schedule_without_a_supervisor_says_cron(tmp_path):
    res = install.install_schedule(
        every=300,
        use_whenthen=False,
        home=tmp_path,
        platform="linux",
        run=FakeRun(),
        which=_which(False),
    )
    assert res["loaded"].startswith("no launchd or systemd: add to cron")


# hatchway#132: smaller root edges


def test_folders_write_atomic_makes_are_private_whatever_the_umask(tmp_path):
    """Item 1: as root under umask 0, `mkdir -p` makes folders anyone can plant a link in."""
    import os

    from hatchway.snapshot import write_atomic

    old = os.umask(0)
    try:
        write_atomic(tmp_path / "a" / "b" / "c" / "f.json", "{}")
    finally:
        os.umask(old)
    for part in ("a", "a/b", "a/b/c"):
        assert (tmp_path / part).stat().st_mode & 0o777 == 0o700, part
    assert (tmp_path / "a/b/c/f.json").stat().st_mode & 0o777 == 0o600


def test_a_folder_that_exists_keeps_its_mode(tmp_path):
    from hatchway.snapshot import write_atomic

    (tmp_path / "shared").mkdir(mode=0o755)
    (tmp_path / "shared").chmod(0o755)
    write_atomic(tmp_path / "shared" / "f", "x")
    assert (tmp_path / "shared").stat().st_mode & 0o777 == 0o755


def test_root_never_removes_the_snapshot_timer_through_a_home_another_user_owns(
    tmp_path, monkeypatch
):
    """Item 2: the removal unlinks fixed names, but through a HOME another user can steer."""
    import os

    from hatchway import install

    home = tmp_path / "home"
    unit_dir = home / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "hatchway-snapshot.timer").write_text("x")
    if os.geteuid() == 0:
        os.chown(home, 65534, 65534)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setattr(install.sys, "platform", "linux")
    monkeypatch.setattr(install.shutil, "which", lambda n: "/usr/bin/" + n)
    ran = []
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: ran.append(a))
    with pytest.raises(ValueError, match="owned by uid"):
        install._stop_os_timer()
    assert ran == [] and (unit_dir / "hatchway-snapshot.timer").exists()


def test_a_link_loop_is_a_refusal_not_a_traceback(tmp_path):
    """Item 6: `Path.resolve()` raises RuntimeError on a loop before 3.13; `lstat` ELOOP."""
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    with pytest.raises(ValueError, match="cannot be (resolved|read)"):
        jobs.refuse_steerable_path(tmp_path / "a" / "x.service")
