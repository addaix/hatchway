"""``load_user_job``: one loader for the tunnel and the snapshot timer, tested with no real launchctl or systemctl."""

from pathlib import Path

import pytest

from hatchway import install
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
