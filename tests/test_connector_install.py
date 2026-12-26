"""``hatchway connector --install``: the unit it writes and how it is loaded, with stand-ins
for launchctl and systemctl first on ``PATH``; and the words of a unit file, escaped once."""

import plistlib
import sys

import pytest

from hatchway import connector as cn
from hatchway import install, jobs, tunnel
from hatchway.__main__ import main

ALLOW = ["--allow", "github:octocat", "--public-url", "https://box.example.ts.net"]


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A home of its own and a ``PATH`` with nothing on it but the two stand-ins, which note
    how they are called; ``fail`` makes them exit 5."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name in ("launchctl", "systemctl"):
        f = bin_ / name
        f.write_text(
            f'#!/bin/sh\necho "{name} $*" >> "{tmp_path}/calls"\n'
            f'if [ -e "{tmp_path}/fail" ]; then exit 5; fi\n'
        )
        f.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(cn, "hatchway_bin_for_service", lambda: "/opt/hatchway")
    monkeypatch.setattr(sys, "platform", "linux")
    return tmp_path


def _calls(box):
    f = box / "calls"
    return f.read_text().splitlines() if f.exists() else []


def _unit(box):
    return box / "home/.config/systemd/user" / cn.SYSTEMD_UNIT


def test_installing_again_restarts_the_service_with_what_it_is_told_now(box, capsys):
    assert main(["connector", "--profile", "listening", *ALLOW, "--install"]) == 0
    assert main(["connector", "--profile", "beaconry", *ALLOW, "--install"]) == 0
    once = [
        "systemctl --user daemon-reload",
        f"systemctl --user enable {cn.SYSTEMD_UNIT}",
        f"systemctl --user restart {cn.SYSTEMD_UNIT}",
    ]
    assert _calls(box) == once * 2
    assert "--profile beaconry --allow github:octocat " in _unit(box).read_text()
    assert _unit(box).stat().st_mode & 0o777 == 0o600
    out = capsys.readouterr().out
    assert out.count(f"writing {_unit(box)}\n") == 2 and "tailscale funnel" in out


def test_on_macos_the_old_agent_is_booted_out_first(box, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert main(["connector", "--profile", "listening", *ALLOW, "--install"]) == 0
    plist = box / "home/Library/LaunchAgents" / f"{cn.LAUNCHD_LABEL}.plist"
    agent = plistlib.loads(plist.read_bytes())
    assert agent["KeepAlive"] is True and agent["RunAtLoad"] is True
    out, in_ = _calls(box)
    assert out.startswith("launchctl bootout gui/") and out.endswith(f"/{cn.LAUNCHD_LABEL}")
    assert in_.startswith("launchctl bootstrap gui/") and in_.endswith(f" {plist}")


def test_a_dry_run_writes_and_loads_nothing(box, capsys):
    assert main(["connector", "--profile", "listening", *ALLOW, "--install", "--dry-run"]) == 0
    assert f"would write {_unit(box)}" in capsys.readouterr().out
    assert not _unit(box).exists() and not _calls(box)


def test_a_supervisor_that_fails_is_one_line_and_an_exit_status(box, capsys):
    (box / "fail").touch()
    assert main(["connector", "--profile", "listening", *ALLOW, "--install"]) == 1
    said = capsys.readouterr()
    assert said.err == "hatchway: systemctl --user daemon-reload failed (5)\n"
    assert said.out == f"writing {_unit(box)}\n"  # it is there, and not loaded


def test_without_a_supervisor_it_says_what_to_keep_running(box, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(box / "nothing"))
    assert main(["connector", "--profile", "listening", *ALLOW, "--install"]) == 1
    said = capsys.readouterr()
    assert "/opt/hatchway connector --profile listening" in said.err
    assert _unit(box).exists() and "publish" not in said.out


def test_as_root_a_home_another_user_can_steer_is_refused(box, monkeypatch, capsys):
    def refuse(path):
        raise ValueError(f"{path} is owned by uid 1000")

    monkeypatch.setattr(install, "root_environment", lambda: None)
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    monkeypatch.setattr(jobs, "refuse_steerable_path", refuse)
    for extra in ([], ["--dry-run"]):
        args = ["connector", "--profile", "listening", *ALLOW, "--install", *extra]
        assert main(args) == 2
        said = capsys.readouterr()
        assert "owned by uid 1000" in said.err and "wr" not in said.out
    assert not _calls(box) and not _unit(box).exists()


ODD = ["/opt/a b/x", "R&D <1>", "50% of $HOME", 'say "hi"', "back\\slash", "", ";", "plain"]


def test_each_launchd_agent_gives_its_words_as_they_are(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "R&D"))
    log = tmp_path / "R&D" / "connector.log"
    (text,) = cn.connector_units(ODD, log=log, home=tmp_path, platform="darwin").values()
    agent = plistlib.loads(text.encode())
    assert agent["ProgramArguments"] == ODD and agent["StandardOutPath"] == str(log)
    (text,) = install.schedule_units(
        binary="/opt/R&D/hatchway", platform="darwin", home=tmp_path
    ).values()
    agent = plistlib.loads(text.encode())
    assert agent["ProgramArguments"] == ["/opt/R&D/hatchway", "snapshot"]
    assert agent["StandardErrorPath"] == str(tmp_path / "R&D" / "snapshot.log")


def test_each_systemd_unit_gives_its_words_as_they_are(tmp_path):
    (text,) = cn.connector_units(
        ODD, log=tmp_path / "l", home=tmp_path, platform="linux"
    ).values()
    line = next(x for x in text.splitlines() if x.startswith("ExecStart="))
    assert line == (
        'ExecStart="/opt/a b/x" "R&D <1>" "50%% of $$HOME" "say \\"hi\\"" "back\\\\slash" "" ";" plain'
    )
    service = install.schedule_units(binary="/opt/a b/$x", platform="linux", home=tmp_path)
    text = service[str(tmp_path / ".config/systemd/user/hatchway-snapshot.service")]
    assert '\nExecStart="/opt/a b/$x" snapshot\n' in text


def test_the_tunnel_s_unit_is_written_the_same_way(tmp_path):
    (text,) = tunnel.tunnel_units("me@host", 2222, home=tmp_path, platform="linux").values()
    assert "\nExecStart=/usr/bin/ssh -N -o " in text
    assert text.count(" -R 127.0.0.1:2222:127.0.0.1:22 me@host\n") == 1


@pytest.mark.parametrize(
    "command", [["connector", *ALLOW, "--install"], ["schedule", "--no-whenthen"]]
)
@pytest.mark.parametrize("loop", [False, True])
def test_a_unit_that_cannot_be_written_is_one_line(box, monkeypatch, capsys, command, loop):
    monkeypatch.setattr(install, "hatchway_bin", lambda: "/opt/hatchway")
    (box / "home").mkdir()
    if loop:
        (box / "home/.config").symlink_to(".config")
    else:
        (box / "home/.config").write_text("a file where the folder should be")
    assert main(command) == 1
    said = capsys.readouterr().err.splitlines()
    assert len(said) == 1 and _calls(box) == []
    assert said[0].startswith(f"hatchway: {box}/home/.config/systemd/user/")
    assert " cannot be written: " in said[0]
