"""``hatchway tunnel``: the rendered job and the commands, asserted without loading anything."""

import subprocess

import pytest

from hatchway import tunnel
from hatchway.__main__ import main


class FakeRun:
    def __init__(self, returncode=0):
        self.calls, self.returncode = [], returncode

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(argv, self.returncode)


def test_the_ssh_command_binds_loopback_on_both_ends_and_fails_loudly():
    argv = tunnel.tunnel_argv("me@host", 2222, ssh="/usr/bin/ssh")
    assert argv[0] == "/usr/bin/ssh" and argv[-1] == "me@host"
    assert "127.0.0.1:2222:127.0.0.1:22" in argv
    assert "ExitOnForwardFailure=yes" in argv and "BatchMode=yes" in argv and "-N" in argv


@pytest.mark.parametrize("server", ["-oProxyCommand=x", "", "a b", "a;b", "$(x)", "a\nb", "-R"])
def test_a_server_that_ssh_could_read_as_an_option_or_a_shell_word_is_refused(server):
    with pytest.raises(ValueError):
        tunnel.tunnel_argv(server, 2222)


@pytest.mark.parametrize("port", [0, 65536, -1, True, "22"])
def test_a_bad_port_is_refused(port):
    with pytest.raises(ValueError):
        tunnel.tunnel_argv("host", port)


def test_the_launchd_plist(tmp_path):
    ((path, text),) = tunnel.tunnel_units("host", 2222, home=tmp_path, platform="darwin", ssh="/usr/bin/ssh").items()
    assert path == str(tmp_path / "Library/LaunchAgents/io.github.hatchway.tunnel-2222.plist")
    for want in (
        "<key>KeepAlive</key><true/>",
        "<key>RunAtLoad</key><true/>",
        "<key>ThrottleInterval</key><integer>30</integer>",
        "<string>127.0.0.1:2222:127.0.0.1:22</string>",
        "<string>host</string>",
    ):
        assert want in text


def test_the_systemd_unit(tmp_path):
    ((path, text),) = tunnel.tunnel_units("me@host", 2222, home=tmp_path, platform="linux", ssh="/usr/bin/ssh").items()
    assert path.endswith(".config/systemd/user/io.github.hatchway.tunnel-2222.service")
    assert "ExecStart=/usr/bin/ssh -N -o BatchMode=yes" in text and "-R 127.0.0.1:2222:127.0.0.1:22 me@host" in text
    assert "Restart=always" in text and "WantedBy=default.target" in text


def test_a_dry_run_writes_and_runs_nothing(tmp_path):
    run = FakeRun()
    res = tunnel.install_tunnel("host", 2222, dry_run=True, home=tmp_path, platform="linux", run=run)
    assert res["dry_run"] and not run.calls and not list(tmp_path.rglob("*"))


def test_install_writes_the_unit_and_issues_the_systemd_commands(tmp_path):
    run = FakeRun()
    res = tunnel.install_tunnel("host", 2222, home=tmp_path, platform="linux", run=run, which=lambda n: f"/usr/bin/{n}")
    assert [c[:3] for c in run.calls] == [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable"]]
    assert "io.github.hatchway.tunnel-2222.service" in run.calls[1][-1]
    assert all(__import__("pathlib").Path(f).is_file() for f in res["files"])


def test_install_on_macos_boots_out_then_bootstraps(tmp_path):
    run = FakeRun()
    tunnel.install_tunnel("host", 2222, home=tmp_path, platform="darwin", run=run, which=lambda n: "/usr/bin/ssh")
    assert [c[1] for c in run.calls] == ["bootout", "bootstrap"]


def test_remove_stops_the_job_and_deletes_only_its_files(tmp_path):
    run = FakeRun()
    tunnel.install_tunnel("host", 2222, home=tmp_path, platform="linux", run=FakeRun(), which=lambda n: "/x")
    other = tunnel.tunnel_units("host", 2223, home=tmp_path, platform="linux")
    for p, t in other.items():
        __import__("pathlib").Path(p).write_text(t)
    assert tunnel.remove_tunnel(2222, dry_run=True, home=tmp_path, platform="linux")["would_remove"]
    res = tunnel.remove_tunnel(2222, home=tmp_path, platform="linux", run=run)
    assert len(res["removed"]) == 1 and run.calls[0][:3] == ["systemctl", "--user", "disable"]
    assert all(__import__("pathlib").Path(p).exists() for p in other)


def test_status_probes_the_far_end_over_ssh(tmp_path):
    up, down = FakeRun(0), FakeRun(1)
    assert tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=up)["listening"]
    assert up.calls[0][-2:] == ["host", "nc -z 127.0.0.1 2222"]
    assert not tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=down)["listening"]

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("ssh", 1)

    assert not tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=boom)["listening"]


def test_the_command_line_dry_run_and_bad_server(capsys):
    assert main(["tunnel", "--to", "host", "--dry-run"]) == 0
    assert "tunnel-2222" in capsys.readouterr().out
    assert main(["tunnel", "--to=-oFoo=bar", "--dry-run"]) == 2
