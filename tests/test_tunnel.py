"""``hatchway tunnel``: the rendered job and the commands, asserted without loading anything."""

import plistlib
import re
import subprocess
from pathlib import Path

import pytest

from hatchway import jobs, tunnel
from hatchway.__main__ import main

_TRUSTS_JOB_FILES = tunnel._trusts_job_files  # the real one: the fixture below replaces it


@pytest.fixture(autouse=True)
def _not_root(monkeypatch):
    """These tests read job files as their owner would; root's own path has its tests."""
    monkeypatch.setattr(tunnel, "_trusts_job_files", lambda home=None: True)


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


@pytest.mark.parametrize(
    "server", ["-oProxyCommand=x", "", "a b", "a;b", "$(x)", "a\nb", "-R"]
)
def test_a_server_that_ssh_could_read_as_an_option_or_a_shell_word_is_refused(server):
    with pytest.raises(ValueError):
        tunnel.tunnel_argv(server, 2222)


@pytest.mark.parametrize("port", [0, 65536, -1, True, "22"])
def test_a_bad_port_is_refused(port):
    with pytest.raises(ValueError):
        tunnel.tunnel_argv("host", port)


def test_the_launchd_plist(tmp_path):
    ((path, text),) = tunnel.tunnel_units(
        "host", 2222, home=tmp_path, platform="darwin", ssh="/usr/bin/ssh"
    ).items()
    assert path == str(
        tmp_path / "Library/LaunchAgents/io.github.hatchway.tunnel-host-2222.plist"
    )
    for want in (
        "<key>KeepAlive</key><true/>",
        "<key>RunAtLoad</key><true/>",
        "<key>ThrottleInterval</key><integer>30</integer>",
        "<string>127.0.0.1:2222:127.0.0.1:22</string>",
        "<string>host</string>",
    ):
        assert want in text


def test_the_systemd_unit(tmp_path):
    ((path, text),) = tunnel.tunnel_units(
        "me@host", 2222, home=tmp_path, platform="linux", ssh="/usr/bin/ssh"
    ).items()
    assert path.endswith(".config/systemd/user/io.github.hatchway.tunnel-me-host-2222.service")
    assert (
        "ExecStart=/usr/bin/ssh -N -o BatchMode=yes" in text
        and "-R 127.0.0.1:2222:127.0.0.1:22 me@host" in text
    )
    assert "Restart=always" in text and "WantedBy=default.target" in text


def test_a_dry_run_writes_and_runs_nothing(tmp_path):
    run = FakeRun()
    res = tunnel.install_tunnel(
        "host", 2222, dry_run=True, home=tmp_path, platform="linux", run=run
    )
    # it only reads the ssh configuration (`ssh -G`), to say what the install would refuse
    assert res["dry_run"] and not list(tmp_path.rglob("*"))
    assert [c[1:] for c in run.calls] == [["-G", *tunnel.SSH_OPTIONS, "host"]]


def test_install_writes_the_unit_and_issues_the_systemd_commands(tmp_path):
    run = FakeRun()
    res = tunnel.install_tunnel(
        "host", 2222, home=tmp_path, platform="linux", run=run, which=lambda n: f"/usr/bin/{n}"
    )
    # the alias's own forwards, looked up first, with the ssh the job will run
    assert run.calls[0] == ["/usr/bin/ssh", "-G", *tunnel.SSH_OPTIONS, "host"]
    assert [c[2] for c in run.calls[1:4]] == ["daemon-reload", "enable", "restart"]
    # restart: a changed unit must take effect; only then is a master an older job left
    # behind asked to drop its forward (result ignored)
    assert run.calls[4] == [
        "/usr/bin/ssh", "-O", "cancel", "-R", "127.0.0.1:2222:127.0.0.1:22", "host"
    ]  # fmt: skip
    assert "io.github.hatchway.tunnel-host-2222.service" in run.calls[3][-1]
    assert all(__import__("pathlib").Path(f).is_file() for f in res["files"])


def test_install_on_macos_boots_out_then_bootstraps(tmp_path):
    run = FakeRun()
    tunnel.install_tunnel(
        "host", 2222, home=tmp_path, platform="darwin", run=run, which=lambda n: "/usr/bin/ssh"
    )
    assert [c[1] for c in run.calls] == ["-G", "bootout", "bootstrap", "-O"]


def test_remove_stops_the_job_and_deletes_only_its_files(tmp_path):
    run = FakeRun()
    tunnel.install_tunnel(
        "host", 2222, home=tmp_path, platform="linux", run=FakeRun(), which=lambda n: "/x"
    )
    other = {
        **tunnel.tunnel_units("host", 2223, home=tmp_path, platform="linux"),
        **tunnel.tunnel_units("other", 2222, home=tmp_path, platform="linux"),
    }
    for p, t in other.items():
        __import__("pathlib").Path(p).write_text(t)
    assert tunnel.remove_tunnel("host", 2222, dry_run=True, home=tmp_path, platform="linux")[
        "would_remove"
    ]
    res = tunnel.remove_tunnel("host", 2222, home=tmp_path, platform="linux", run=run)
    assert len(res["removed"]) == 1 and run.calls[0][:3] == ["systemctl", "--user", "disable"]
    assert all(__import__("pathlib").Path(p).exists() for p in other)


def test_status_asks_the_far_end_once_over_ssh(tmp_path):
    up = Far("LISTEN 0 128 127.0.0.1:2222 0.0.0.0:*\n")
    res = tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=up)
    assert (res["listening"], res["exposed"]) == (True, False)
    probes = [c for c in up.calls if "-G" not in c]
    assert len(probes) == 1 and probes[0][-2] == "host"
    assert probes[0][-1] == tunnel.far_probe_command(2222, token=_token_in(probes[0]))
    assert _token_in(probes[0])  # a token made for this probe
    # nc said no and the socket list does not show the port: down
    down = Far("LISTEN 0 128 127.0.0.1:22 0.0.0.0:*\n", listening=False)
    assert (
        tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=down)[
            "listening"
        ]
        is False
    )

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("ssh", 1)

    for run in (boom, FakeRun(255)):  # ssh could not ask: unknown, not "no"
        res = tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=run)
        assert res["listening"] is None and res["exposed"] is None


def test_the_command_line_dry_run_and_bad_server(capsys):
    assert main(["tunnel", "--to", "host", "--dry-run"]) == 0
    assert "tunnel-host-2222" in capsys.readouterr().out
    assert main(["tunnel", "--to=-oFoo=bar", "--dry-run"]) == 2


def test_systemd_quoting_doubles_percent_and_dollar_and_escapes_quotes():
    assert tunnel._quote_systemd('/a b/%h$X"') == '"/a b/%%h$$X\\""'
    assert tunnel._quote_systemd("-oX=1") == "-oX=1"
    ((_, text),) = tunnel.tunnel_units(
        "host", 2222, home="/h", platform="linux", ssh="/x%i/ssh"
    ).items()
    assert "ExecStart=/x%%i/ssh " in text


def test_a_platform_without_launchd_or_systemd_is_refused(tmp_path):
    with pytest.raises(ValueError, match="win32"):
        tunnel.install_tunnel("host", 2222, home=tmp_path, platform="win32", run=FakeRun())
    with pytest.raises(ValueError):
        tunnel.remove_tunnel("host", 2222, platform="freebsd13", run=FakeRun())


def test_two_servers_on_one_port_get_two_jobs(tmp_path):
    a = tunnel.tunnel_units("a", 2222, home=tmp_path, platform="linux")
    b = tunnel.tunnel_units("b", 2222, home=tmp_path, platform="linux")
    assert not set(a) & set(b)


def test_the_command_line_exit_codes(capsys, monkeypatch):
    monkeypatch.setattr(tunnel, "tunnel_status", lambda *a, **k: {"listening": False})
    assert main(["tunnel", "--to", "host", "--status"]) == 1
    up = {"listening": True, "exposed": False, "bound": ["127.0.0.1"]}
    monkeypatch.setattr(tunnel, "tunnel_status", lambda *a, **k: up)
    assert main(["tunnel", "--to", "host", "--status"]) == 0
    # listening, but where it is bound is unknown: never reported as safe
    monkeypatch.setattr(tunnel, "tunnel_status", lambda *a, **k: {**up, "exposed": None})
    assert main(["tunnel", "--to", "host", "--status"]) == 1
    assert "unknown" in capsys.readouterr().err
    assert main(["tunnel", "--to", "host", "--remove", "--dry-run"]) == 0


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_job_for_another_server_with_the_same_label_is_never_replaced_or_removed(
    tmp_path, platform
):
    """``me@host`` and ``me-host`` fold to one label (kept, so installed jobs keep their
    names): installing or removing one must not replace or remove the other's job."""
    from hatchway.tunnel import install_tunnel, installed_server, label, remove_tunnel

    assert label("me@host", 2222) == label("me-host", 2222)
    calls = []

    def run(*a, **k):
        calls.append(a)
        return subprocess.CompletedProcess(a, 0, "", "")

    kw = {"home": tmp_path, "platform": platform, "run": run, "which": lambda n: "/bin/" + n}
    [path] = install_tunnel("me@host", 2222, **kw)["files"]
    assert installed_server(path) == "me@host"
    with pytest.raises(ValueError, match="me@host"):
        install_tunnel("me-host", 2222, **kw)
    with pytest.raises(ValueError, match="me@host"):
        remove_tunnel("me-host", 2222, home=tmp_path, platform=platform, run=run)
    assert installed_server(path) == "me@host"
    install_tunnel("me@host", 2222, **kw)  # the same server again: replaced, as before
    assert remove_tunnel("me@host", 2222, home=tmp_path, platform=platform, run=run)["removed"]


class SshG(FakeRun):
    """``ssh -G`` answers with ``config``; every other command succeeds silently."""

    def __init__(self, config, returncode=0, err=""):
        super().__init__(returncode)
        self.config, self.err = config, err

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        out = self.config if list(argv[1:2]) == ["-G"] else ""
        return subprocess.CompletedProcess(argv, self.returncode, stdout=out, stderr=self.err)


def test_an_alias_that_adds_its_own_forwards_is_refused_and_nothing_is_written(tmp_path):
    run = SshG("hostname h\nremoteforward 9000 localhost:9000\nuser me\n")
    with pytest.raises(ValueError, match="remoteforward 9000"):
        tunnel.install_tunnel(
            "alias", 2222, home=tmp_path, platform="linux", run=run, which=lambda n: n
        )
    assert run.calls == [["ssh", "-G", *tunnel.SSH_OPTIONS, "alias"]] and not list(
        tmp_path.rglob("*.service")
    )


def test_an_alias_without_forwards_has_nothing_to_refuse():
    assert tunnel.config_forwards("h", run=SshG("hostname h\nuser me\nport 22\n")) == []


def _token_in(argv) -> str:
    """The token the probe command was given (the marks it will print end in it)."""
    m = re.search(r"hatchway:sockets-begin:(\w+)", argv[-1])
    return m.group(1) if m else ""


class Far(FakeRun):
    """The server: ``nc`` reaches the port when ``listening``; the socket listing is ``sockets``."""

    def __init__(self, sockets, listening=True):
        super().__init__(0)
        self.sockets, self.listening = sockets, listening

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if "-G" in argv:  # the config check: nothing added
            return subprocess.CompletedProcess(argv, 0, stdout="port 22\n", stderr="")
        listening, begin, end = tunnel.probe_marks(_token_in(argv))
        out = (listening + "\n" if self.listening else "") + begin + "\n"
        out += self.sockets
        if self.sockets:  # a listing that succeeded ends with its mark
            out += ("" if out.endswith("\n") else "\n") + end + "\n"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")


@pytest.mark.parametrize(
    "sockets,exposed",
    [
        ("LISTEN 0 128 127.0.0.1:2222 0.0.0.0:*\n", False),
        ("LISTEN 0 128 0.0.0.0:2222 0.0.0.0:*\nLISTEN 0 128 [::]:2222 [::]:*\n", True),
        ("tcp4 0 0 *.2222 *.* LISTEN\n", True),
        ("", None),  # no ss or netstat there: unknown, never "safe"
    ],
)
def test_status_says_whether_the_far_end_listens_beyond_loopback(tmp_path, sockets, exposed):
    res = tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=Far(sockets))
    assert res["listening"] is True and res["exposed"] is exposed


def test_status_exits_1_when_the_far_end_is_exposed(capsys, monkeypatch):
    monkeypatch.setattr(
        tunnel,
        "tunnel_status",
        lambda *a, **k: {"listening": True, "exposed": True, "bound": ["0.0.0.0"]},
    )
    assert main(["tunnel", "--to", "host", "--status"]) == 1
    assert "GatewayPorts" in capsys.readouterr().err


@pytest.mark.parametrize(
    "line", ["clearallforwardings yes", "tunnel point-to-point", "localforward 8080 x:80"]
)
def test_a_config_that_clears_or_adds_forwards_is_refused(line):
    config = f"hostname h\nclearallforwardings no\ntunnel false\n{line}\n"
    assert tunnel.config_forwards("h", run=SshG(config)) == [line]


def test_the_default_ssh_config_settings_are_not_refused():
    assert (
        tunnel.config_forwards("h", run=SshG("clearallforwardings no\ntunnel false\n")) == []
    )


def test_a_dry_run_says_what_the_install_would_refuse(tmp_path):
    with pytest.raises(ValueError, match="remoteforward"):
        tunnel.install_tunnel(
            "alias",
            2222,
            dry_run=True,
            home=tmp_path,
            platform="linux",
            run=SshG("remoteforward 9000 localhost:9000\n"),
            which=lambda n: n,
        )


@pytest.mark.parametrize(
    "sockets,exposed",
    [
        ("LISTEN 0 128 127.0.0.1%lo:2222 0.0.0.0:*", False),
        ("LISTEN 0 128 [::ffff:127.0.0.1]:2222 [::]:*", False),
        ("LISTEN 0 128 127.0.0.2:2222 0.0.0.0:*", False),
        ("LISTEN 0 128 0.0.0.0:2222 0.0.0.0:*", True),
        ("tcp6 0 0 :::2222 :::* LISTEN", True),
        (
            "unix 2 [ ACC ] STREAM LISTENING 1 /run/x.2222\ntcp4 0 0 127.0.0.1.2222 *.* LISTEN",
            False,
        ),
    ],
)
def test_where_the_far_end_is_bound(sockets, exposed):
    binds = tunnel.far_binds(sockets, 2222)
    assert binds and (not all(tunnel.is_loopback(a) for a in binds)) is exposed


def test_without_nc_the_socket_list_says_whether_it_listens(tmp_path):
    up = tunnel.tunnel_status(
        "h",
        2222,
        home=tmp_path,
        platform="linux",
        run=Far("LISTEN 0 1 127.0.0.1:2222 *:*", listening=False),
    )
    assert (up["listening"], up["exposed"]) == (True, False)
    down = tunnel.tunnel_status(
        "h",
        2222,
        home=tmp_path,
        platform="linux",
        run=Far("LISTEN 0 1 127.0.0.1:22 *:*", listening=False),
    )
    assert (down["listening"], down["exposed"]) == (False, None)
    unknown = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Far("", listening=False)
    )
    assert unknown["listening"] is None


def test_a_job_file_is_written_private_and_through_a_link(tmp_path):
    from hatchway.jobs import load_user_job

    target = tmp_path / "real" / "x.service"
    target.parent.mkdir()
    target.write_text("old")
    link = tmp_path / "x.service"
    link.symlink_to(target)
    load_user_job(
        "x", {str(link): "new"}, platform="linux", run=FakeRun(), which=lambda n: None
    )
    assert link.is_symlink() and target.read_text() == "new"
    assert target.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in target.parent.iterdir()] == ["x.service"]  # no temporary left


def test_a_config_ssh_cannot_read_is_refused_not_installed(tmp_path):
    """``ssh -G`` failing (e.g. an option this ssh does not know) never reads as "no forwards"."""
    run = SshG(
        "", returncode=255, err="/x/config: line 3: Bad configuration option: usekeychain"
    )
    with pytest.raises(
        ValueError, match="cannot read the ssh configuration.*Bad configuration option"
    ):
        tunnel.install_tunnel(
            "alias", 2222, home=tmp_path, platform="linux", run=run, which=lambda n: n
        )
    assert not list(tmp_path.rglob("*.service"))


def test_the_config_is_read_with_the_jobs_own_options():
    run = SshG("forkafterauthentication yes\n")
    assert tunnel.config_forwards("h", ssh="/x/ssh", run=run) == [
        "forkafterauthentication yes"
    ]
    assert run.calls[0] == ["/x/ssh", "-G", *tunnel.SSH_OPTIONS, "h"]
    assert "ControlPath=none" in tunnel.SSH_OPTIONS


def test_a_failed_atomic_write_leaves_the_target_and_no_temporary(tmp_path, monkeypatch):
    import importlib

    snapshot = importlib.import_module("hatchway.snapshot")

    target = tmp_path / "x.service"
    target.write_text("old")

    def fail(*a):
        raise OSError("disk full")

    monkeypatch.setattr(snapshot.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        snapshot.write_atomic(target, "new")
    assert target.read_text() == "old" and [p.name for p in tmp_path.iterdir()] == [
        "x.service"
    ]


def test_a_banner_on_stdout_is_not_a_socket_listing(tmp_path):
    class Banner(Far):
        def __call__(self, argv, **kw):
            res = super().__call__(argv, **kw)
            if "-G" not in argv:
                # a banner that forges every mark, ahead of the real begin mark
                res.stdout = (
                    f"{tunnel.SOCKETS_BEGIN}\nLISTEN 0 1 127.0.0.1:2222 *:*\n{tunnel.SOCKETS_MARK}\n"
                    + res.stdout
                )
            return res

    # neither nc nor ss/netstat there: the banner alone must read as unknown, not as down
    res = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Banner("", listening=False)
    )
    assert (res["listening"], res["exposed"]) == (None, None)


def test_status_reads_the_ssh_configuration_again_and_exits_1_on_a_forward(
    tmp_path, capsys, monkeypatch
):
    class Fwd(Far):
        def __call__(self, argv, **kw):
            if "-G" in argv:
                return subprocess.CompletedProcess(
                    argv, 0, stdout="localforward 8080 x:80\n", stderr=""
                )
            return super().__call__(argv, **kw)

    res = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Fwd("LISTEN 0 1 127.0.0.1:2222 *:*")
    )
    assert res["config_forwards"] == ["localforward 8080 x:80"] and res["listening"] is True
    monkeypatch.setattr(tunnel, "tunnel_status", lambda *a, **k: res)
    assert main(["tunnel", "--to", "h", "--status"]) == 1
    assert "ssh configuration" in capsys.readouterr().err


def test_an_unreadable_configuration_is_reported_in_status_not_raised(tmp_path):
    res = tunnel.tunnel_status("h", 2222, home=tmp_path, platform="linux", run=FakeRun(255))
    assert res["config_forwards"] == [] and "cannot read" in res["config_error"]
    assert "6.8" in res["config_error"]  # names the likely cause


TOKEN = "ab12cd34"


def _run_probe(shell, tmp_path, *, with_ss):
    """The probe text under ``shell -c`` with stub ``nc``/``ss`` (and ``sh``) as the only commands."""
    import shutil

    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    sh = shutil.which("sh")
    for name, body in (("nc", "exit 0"), ("ss", "echo 'LISTEN 0 1 127.0.0.1:2222 *:*'")):
        if name == "ss" and not with_ss:
            continue
        stub = bin_ / name
        stub.write_text(f"#!{sh}\n{body}\n")
        stub.chmod(0o755)
    if not (bin_ / "sh").exists():
        (bin_ / "sh").symlink_to(sh)
    env = {"PATH": str(bin_)}
    cmd = tunnel.far_probe_command(2222, token=TOKEN)
    return subprocess.run(
        [shell, "-c", cmd], capture_output=True, text=True, env=env, check=False
    ).stdout.split("\n")


@pytest.mark.parametrize("shell", ["sh", "csh", "tcsh"])
def test_the_probe_runs_in_any_login_shell(tmp_path, shell):
    import shutil

    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    shell = shutil.which(shell)
    out = _run_probe(shell, tmp_path, with_ss=True)
    listening, begin, end = tunnel.probe_marks(TOKEN)
    assert [listening, begin] == out[:2] and end in out
    # without ss or netstat there: the listing's mark never comes, but nc still answered
    (tmp_path / "nols").mkdir()
    out = _run_probe(shell, tmp_path / "nols", with_ss=False)
    assert listening in out and end not in out


def test_remove_cancels_with_the_installed_local_port_and_dry_run_cancels_nothing(tmp_path):
    kw = {"home": tmp_path, "platform": "linux", "which": lambda n: "/usr/bin/ssh"}
    tunnel.install_tunnel("host", 2222, local_port=2200, run=FakeRun(), **kw)
    dry = FakeRun()
    tunnel.remove_tunnel("host", 2222, dry_run=True, run=dry, home=tmp_path, platform="linux")
    assert dry.calls == []
    run = FakeRun()
    tunnel.remove_tunnel("host", 2222, run=run, **kw)
    assert [
        "/usr/bin/ssh", "-O", "cancel", "-R", "127.0.0.1:2222:127.0.0.1:2200", "host"
    ] in run.calls  # fmt: skip

    def boom(argv, **k):
        raise OSError("no ssh")

    tunnel.install_tunnel("host", 2222, run=FakeRun(), **kw)
    tunnel.remove_tunnel(
        "host",
        2222,
        run=lambda argv, **k: boom(argv) if "-O" in argv else FakeRun()(argv),
        **kw,
    )


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_status_reads_the_configuration_with_the_ssh_the_job_runs(tmp_path, platform):
    """The unit names the ssh it runs; a different `ssh` first on PATH must not be asked."""
    kw = {"home": tmp_path, "platform": platform, "which": lambda n: "/usr/bin/ssh"}
    mine = _an_ssh(tmp_path / "my ssh")  # it must exist: a gone one falls back (#120)
    tunnel.install_tunnel("h", 2222, ssh=mine, run=FakeRun(), **kw)
    seen = []

    class Spy(Far):
        def __call__(self, argv, **k):
            seen.append(list(argv))
            return super().__call__(argv, **k)

    tunnel.tunnel_status("h", 2222, run=Spy("LISTEN 0 1 127.0.0.1:2222 *:*"), **kw)
    assert any("-G" in a and a[0] == mine for a in seen), seen
    assert all(a[0] == mine for a in seen), seen  # the far probe too: one ssh for both
    # an explicit ssh wins over the unit's
    seen.clear()
    tunnel.tunnel_status(
        "h", 2222, ssh="/x/ssh", run=Spy("LISTEN 0 1 127.0.0.1:2222 *:*"), **kw
    )
    assert any("-G" in a and a[0] == "/x/ssh" for a in seen), seen


def test_status_without_an_installed_unit_falls_back_to_the_path_ssh(tmp_path):
    seen = []

    class Spy(Far):
        def __call__(self, argv, **k):
            seen.append(list(argv))
            return super().__call__(argv, **k)

    tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", which=lambda n: "/bin/which-ssh",
        run=Spy("LISTEN 0 1 127.0.0.1:2222 *:*"),
    )  # fmt: skip
    assert any("-G" in a and a[0] == "/bin/which-ssh" for a in seen), seen


@pytest.mark.parametrize("text", ["", "[Service]\nRestart=always\n", "ExecStart=\n"])
def test_installed_ssh_of_an_unreadable_unit_is_none(tmp_path, text):
    f = tmp_path / "u.service"
    f.write_text(text)
    assert tunnel.installed_ssh(f) is None
    assert tunnel.installed_ssh(tmp_path / "missing.service") is None


def test_a_solaris_netstat_listener_is_read_and_a_non_listener_is_not():
    solaris = "      *.2222               *.*                0      0 128000      0 LISTEN"
    assert tunnel.far_binds(solaris, 2222) == ["*"]
    res = tunnel.tunnel_status(
        "h", 2222, home="/nonexistent", platform="linux", run=Far(solaris, listening=False)
    )
    assert res["listening"] is True and res["exposed"] is True


def test_without_a_supervisor_the_install_leaves_a_hand_run_tunnel_s_forward_alone(tmp_path):
    run = FakeRun()
    res = tunnel.install_tunnel(
        "host",
        2222,
        home=tmp_path,
        platform="linux",
        run=run,
        which=lambda n: "/usr/bin/ssh" if n == "ssh" else None,
    )
    assert "run the ssh command yourself" in res["loaded"]
    assert not any("-O" in c for c in run.calls)


def _an_ssh(tmp_path, name="ssh"):
    """An executable file standing for an ssh installed somewhere else."""
    path = tmp_path / "opt" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return str(path)


def test_remove_cancels_with_the_ssh_written_in_the_unit(tmp_path):
    kw = {"home": tmp_path, "platform": "linux"}
    own = _an_ssh(tmp_path)
    tunnel.install_tunnel("host", 2222, run=FakeRun(), ssh=own, **kw)
    run = FakeRun()
    tunnel.remove_tunnel("host", 2222, run=run, which=lambda n: "/usr/bin/ssh", **kw)
    cancels = [c for c in run.calls if "-O" in c]
    assert cancels and all(c[0] == own for c in cancels)


def test_remove_falls_back_to_the_path_ssh_when_the_unit_s_is_gone(tmp_path):
    kw = {"home": tmp_path, "platform": "linux"}
    tunnel.install_tunnel("host", 2222, run=FakeRun(), ssh="/gone/bin/ssh", **kw)
    run = FakeRun()
    tunnel.remove_tunnel("host", 2222, run=run, which=lambda n: "/usr/bin/ssh", **kw)
    assert [c[0] for c in run.calls if "-O" in c] == ["/usr/bin/ssh"]


def test_a_reinstall_frees_the_old_job_s_forward_with_its_own_ssh(tmp_path):
    kw = {"home": tmp_path, "platform": "linux", "which": lambda n: f"/usr/bin/{n}"}
    old = _an_ssh(tmp_path / "old")  # only a program named ssh is taken for one
    tunnel.install_tunnel("host", 2222, local_port=2200, run=FakeRun(), ssh=old, **kw)
    run = FakeRun()
    tunnel.install_tunnel("host", 2222, run=run, **kw)
    cancels = [(c[0], c[-2]) for c in run.calls if "-O" in c]
    assert cancels == [
        ("/usr/bin/ssh", "127.0.0.1:2222:127.0.0.1:22"),
        (old, "127.0.0.1:2222:127.0.0.1:2200"),
    ]


def test_the_status_probe_opens_no_forward_and_no_shared_master(tmp_path):
    run = Far("LISTEN 0 1 127.0.0.1:2222 *:*")
    tunnel.tunnel_status("host", 2222, home=tmp_path, platform="linux", run=run)
    (probe,) = [c for c in run.calls if "-G" not in c]
    assert "ClearAllForwardings=yes" in probe and "ControlPath=none" in probe


def test_only_what_lies_between_the_marks_is_the_socket_listing(tmp_path):
    class Trailer(Far):
        def __call__(self, argv, **kw):
            res = super().__call__(argv, **kw)
            if "-G" not in argv:  # an exit handler prints after the probe
                res.stdout += "LISTEN 0 1 0.0.0.0:2222 *:*\n"
            return res

    res = tunnel.tunnel_status(
        "h",
        2222,
        home=tmp_path,
        platform="linux",
        run=Trailer("LISTEN 0 1 127.0.0.1:2222 *:*"),
    )
    assert res["exposed"] is False and res["bound"] == ["127.0.0.1"]


def test_a_listening_mark_away_from_the_begin_mark_is_not_the_probe_s(tmp_path):
    class Forged(Far):
        def __call__(self, argv, **kw):
            res = super().__call__(argv, **kw)
            if "-G" not in argv:  # a banner that says it, then more banner
                res.stdout = f"{tunnel.LISTENING_MARK}\nwelcome\n" + res.stdout
            return res

    res = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Forged("", listening=False)
    )
    assert res["listening"] is None


def test_a_banner_ending_in_the_listening_line_is_not_nc_saying_so(tmp_path):
    class Banner(Far):
        def __call__(self, argv, **kw):
            res = super().__call__(argv, **kw)
            if "-G" not in argv:  # nc failed there; the banner's last line is the bare mark
                res.stdout = f"welcome\n{tunnel.LISTENING_MARK}\n" + res.stdout
            return res

    res = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Banner("", listening=False)
    )
    assert res["listening"] is None


def test_each_probe_gets_its_own_token_and_a_bad_one_is_refused(tmp_path):
    run = Far("LISTEN 0 1 127.0.0.1:2222 *:*\n")
    for _ in range(2):
        tunnel.tunnel_status("h", 2222, home=tmp_path, platform="linux", run=run)
    tokens = [_token_in(c) for c in run.calls if "-G" not in c]
    assert len(tokens) == 2 and tokens[0] != tokens[1] and all(len(t) >= 16 for t in tokens)
    with pytest.raises(ValueError):
        tunnel.far_probe_command(2222, token="a;b")


def test_a_forged_block_with_the_real_token_ahead_of_the_probe_is_not_read(tmp_path):
    """The second layer: only what follows the last begin mark counts (an rc file that echoes)."""

    class Echo(Far):
        def __call__(self, argv, **kw):
            res = super().__call__(argv, **kw)
            if "-G" not in argv:
                listening, begin, end = tunnel.probe_marks(_token_in(argv))
                res.stdout = (
                    f"{listening}\n{begin}\nLISTEN 0 1 0.0.0.0:2222 *:*\n{end}\n" + res.stdout
                )
            return res

    res = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Echo("LISTEN 0 1 127.0.0.1:2222 *:*\n")
    )
    assert res["exposed"] is False and res["bound"] == ["127.0.0.1"]
    nc_down = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Echo("", listening=False)
    )
    assert (
        nc_down["listening"] is None
    )  # the forged listening line is not the line before the real begin


# --- #120: one ssh for both status questions; job files as systemd and launchd read them

LISTENING = "LISTEN 0 1 127.0.0.1:2222 *:*"


class Spy(Far):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.programs = []

    def __call__(self, argv, **k):
        self.programs.append(argv[0])
        return super().__call__(argv, **k)


def test_an_explicit_ssh_asks_the_far_probe_too(tmp_path):
    run = Spy(LISTENING)
    tunnel.tunnel_status("h", 2222, home=tmp_path, platform="linux", ssh="/x/ssh", run=run)
    assert run.programs == ["/x/ssh", "/x/ssh"]  # the probe and the config check


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a_job_whose_ssh_is_gone_falls_back_to_the_path_ssh_for_both(tmp_path, platform):
    kw = {"home": tmp_path, "platform": platform}
    tunnel.install_tunnel("h", 2222, ssh="/nix/store/gone/bin/ssh", run=FakeRun(), **kw)
    run = Spy(LISTENING)
    res = tunnel.tunnel_status("h", 2222, run=run, which=lambda n: "/bin/path-ssh", **kw)
    assert run.programs == ["/bin/path-ssh", "/bin/path-ssh"]
    assert res["config_error"] is None and res["listening"] is True


def _plist(tmp_path, job):
    f = tmp_path / "t.plist"
    f.write_bytes(plistlib.dumps(job))
    return f


@pytest.mark.parametrize(
    ("job", "ssh"),
    [
        ({"ProgramArguments": [1, "-N"]}, None),  # a hand edit: not a crash
        ({"ProgramArguments": "ssh"}, None),  # a string: not its first character
        ({"ProgramArguments": []}, None),
        ({"ProgramArguments": ["/usr/bin/env", "ssh", "-N"]}, None),  # a wrapper
        ({"Program": "/opt/ssh", "ProgramArguments": ["ssh", "-N"]}, "/opt/ssh"),
        ({"ProgramArguments": ["/opt/homebrew/bin/ssh", "-N"]}, "/opt/homebrew/bin/ssh"),
    ],
)
def test_a_plist_names_its_ssh_only_as_a_path_to_an_ssh(tmp_path, job, ssh):
    assert tunnel.installed_ssh(_plist(tmp_path, job)) == ssh


@pytest.mark.parametrize(
    ("text", "ssh"),
    [
        ("ExecStart=-/usr/bin/ssh -N h\n", "/usr/bin/ssh"),
        ("ExecStart=@/usr/bin/ssh ssh -N h\n", "/usr/bin/ssh"),
        ("ExecStart=+!:/usr/bin/ssh -N h\n", "/usr/bin/ssh"),
        ("ExecStart=/old/ssh -N h\nExecStart=\nExecStart=/new/ssh -N h\n", "/new/ssh"),
        ("ExecStart=/old/ssh -N h\nExecStart=\n", None),
        ("ExecStart = /spaced/ssh -N h\n", "/spaced/ssh"),
        ("ExecStart=/opt/my\\x20tools/ssh -N h\n", "/opt/my tools/ssh"),
        ("ExecStart=/opt/a\\\\x41/ssh -N h\n", None),  # an escaped backslash: unsafe path
        ("ExecStart=/opt/o\\040p/ssh -N h\n", "/opt/o p/ssh"),  # octal
        ('ExecStart="-/usr/bin/ssh" -N h\n', "/usr/bin/ssh"),  # prefixes after unquoting
        ("ExecStart=ssh -N h\n", None),  # not an absolute path
        ("ExecStart=/usr/bin/ssh-keygen -N h\n", None),
        ("ExecStart=/usr/bin/sshpass -p x ssh h\n", None),
        ("ExecStart=%h/bin/ssh -N h\n", str(Path.home() / "bin/ssh")),
        ('ExecStart="/a b/%%x/ssh" -N h\n', "/a b/%x/ssh"),
        ("ExecStart=/usr/bin/env ssh -N h\n", None),
        ("ExecStart=/bin/sh -c 'ssh -N h'\n", None),
    ],
)
def test_a_unit_names_its_ssh_as_systemd_reads_it(tmp_path, text, ssh):
    f = tmp_path / "t.service"
    f.write_text("[Service]\n" + text)
    assert tunnel.installed_ssh(f) == ssh


def test_a_drop_in_s_exec_start_wins_over_the_unit_s(tmp_path):
    f = tmp_path / "t.service"
    f.write_text("[Service]\nExecStart=/usr/bin/ssh -N h\n")
    (tmp_path / "t.service.d").mkdir()
    (tmp_path / "t.service.d" / "override.conf").write_text(
        "[Service]\nExecStart=\nExecStart=/opt/other/ssh -N h\n"
    )
    assert tunnel.installed_ssh(f) == "/opt/other/ssh"


SOLARIS = """
UDP: IPv4
   Local Address         Remote Address       State
-------------------- -------------------- ----------
      *.2223                                Idle
TCP: IPv4
   Local Address        Remote Address    Swind Send-Q Rwind Recv-Q    State
-------------------- -------------------- ----- ------ ----- ------ -----------
      127.0.0.1.2222       *.*                0      0 128000      0 LISTEN
TCP: IPv6
   Local Address                     Remote Address                 Swind Send-Q Rwind  Recv-Q   State      If
--------------------------------- --------------------------------- ----- ------ ------ ------ ----------- -----
      ::1.2222                          *.*                            0      0 128000      0 LISTEN      lo0
SCTP:
        Local Address                   Remote Address          Swind  Send-Q Rwind  Recv-Q StrsI/O  State
------------------------------- ------------------------------- ------ ------ ------ ------ ------- -----------
0.0.0.0.2222                    0.0.0.0                              0      0 102400      0  32/32 LISTEN
"""


def test_solaris_sections_count_tcp_listeners_only_ipv6_with_its_interface():
    assert tunnel.far_binds(SOLARIS, 2222) == ["127.0.0.1", "::1"]


def test_a_solaris_sctp_listener_alone_is_not_a_tcp_one():
    sctp = "SCTP:\n0.0.0.0.2222   0.0.0.0   0  0 102400  0  32/32 LISTEN\n"
    assert tunnel.far_binds(sctp, 2222) == []


def test_a_solaris_non_listener_through_status_is_not_listening(tmp_path):
    # an SCTP listener on the port: a Solaris row the TCP check must pass over
    row = "SCTP:\n0.0.0.0.2222   0.0.0.0   0  0 102400  0  32/32 LISTEN"
    res = tunnel.tunnel_status(
        "h", 2222, home=tmp_path, platform="linux", run=Far(row, listening=False)
    )
    assert res["listening"] is False and res["exposed"] is None and res["bound"] == []


def test_percent_h_is_the_home_the_caller_names(tmp_path):
    f = tmp_path / "t.service"
    f.write_text("[Service]\nExecStart=%h/bin/ssh -N h\n")
    assert tunnel.installed_ssh(f, home=tmp_path) == str(tmp_path / "bin/ssh")


def test_root_never_takes_the_ssh_of_a_job_file(tmp_path, monkeypatch):
    """Not even a file root owns: a user can make one say what they like (/proc/PID/environ)."""
    f = tmp_path / "t.service"
    f.write_text("[Service]\nExecStart=/usr/bin/ssh -N h\n")
    monkeypatch.setattr(tunnel, "_trusts_job_files", lambda home=None: False)
    assert tunnel.installed_ssh(f) is None
    monkeypatch.setattr(tunnel, "_trusts_job_files", lambda home=None: True)
    assert tunnel.installed_ssh(f) == "/usr/bin/ssh"


def test_root_s_status_asks_with_its_own_ssh(tmp_path, monkeypatch):
    """Through tunnel_status, root runs the ssh on its PATH, never the job's."""
    monkeypatch.setattr(tunnel, "_trusts_job_files", lambda home=None: False)
    job = _an_ssh(tmp_path / "old")
    kw = {"home": tmp_path, "platform": "linux"}
    tunnel.install_tunnel("h", 2222, run=FakeRun(), which=lambda n: str(job), **kw)
    units = list(tunnel.tunnel_units("h", 2222, **kw))
    assert tunnel._installed_forward(units, 2222, home=tmp_path)[0] is None


@pytest.mark.parametrize("args", [[1], "me@host", [], [""]])
def test_a_plist_server_of_the_wrong_type_is_none(tmp_path, args):
    f = tmp_path / "t.plist"
    f.write_bytes(plistlib.dumps({"ProgramArguments": args}))
    assert tunnel.installed_server(f) is None  # a string was its last character


@pytest.mark.parametrize(
    ("value", "ssh"),
    [
        ("/opt/a\\x00/ssh h", None),  # a NUL: kept as written, an unsafe path fails the unit
        ("/opt/\\uD800/ssh h", None),  # a surrogate: the same
        ("/opt/\\q/ssh h", None),  # an unknown escape: the same
        ("-/opt/\\q/ssh h", "/usr/bin/ssh"),  # ... unless `-`: the line is dropped
        ("'/opt/x/ssh h", "/usr/bin/ssh"),  # a quote left open in the first word: ignored
        ("/opt/\\777/ssh h", None),  # octal past a byte: an unknown escape
        ("/opt/\\xc3\\xa9/ssh h", None),  # valid: two in force, a unit systemd refuses
    ],
)
def test_a_value_systemd_rejects_is_read_as_systemd_reads_it(tmp_path, value, ssh):
    f = tmp_path / "t.service"
    f.write_text(f"[Service]\nExecStart=/usr/bin/ssh -N h\nExecStart={value}\n")
    assert tunnel.installed_ssh(f) == ssh


def test_only_the_service_section_counts_and_a_backslash_continues_a_line(tmp_path):
    f = tmp_path / "t.service"
    f.write_text(
        "[Unit]\nDescription=x \\\nExecStart=/unit/ssh\n"
        "[Service]\nExecStart=/usr/bin/ssh \\\n  -N h\n[Install]\nExecStart=/x/ssh\n"
    )
    assert tunnel.installed_ssh(f) == "/usr/bin/ssh"


def test_a_unicode_line_separator_is_not_a_line_end(tmp_path):
    f = tmp_path / "t.service"
    f.write_text(
        "[Service]\nExecStart=/usr/bin/ssh -N h\nDescription=a\u2028ExecStart=/opt/b/ssh\n"
    )
    assert tunnel.installed_ssh(f) == "/usr/bin/ssh"  # systemd ends a line only at \n


def test_a_nul_in_a_job_s_ssh_never_blocks_a_removal(tmp_path):
    kw = {"home": tmp_path, "platform": "linux"}
    tunnel.install_tunnel("h", 2222, run=FakeRun(), which=lambda n: "/usr/bin/ssh", **kw)
    (unit,) = tunnel.tunnel_units("h", 2222, **kw)
    text = (
        Path(unit).read_text().replace("ExecStart=/usr/bin/ssh", "ExecStart=/opt/a\\x00/ssh")
    )
    Path(unit).write_text(text)
    res = tunnel.remove_tunnel("h", 2222, run=FakeRun(), which=lambda n: "/usr/bin/ssh", **kw)
    assert res["removed"] and not Path(unit).exists()


def _unit(tmp_path, body):
    f = tmp_path / "t.service"
    f.write_text("[Service]\n" + body)
    return tunnel.installed_ssh(f, home=tmp_path)


def test_bytes_in_an_escape_are_read_as_utf8(tmp_path):
    assert _unit(tmp_path, "ExecStart=/opt/\\xc3\\xa9/ssh h\n") == "/opt/\u00e9/ssh"


@pytest.mark.parametrize(
    "body",
    [
        "ExecStart=/usr/bin/ssh -N h\nExecStart=/opt/b/ssh -N h\n",  # two, no reset
        "ExecStart=/usr/bin/ssh -N h\n",  # with a drop-in below adding one more
    ],
)
def test_two_exec_starts_in_force_name_no_ssh(tmp_path, body):
    """systemd refuses a simple unit with two ExecStart lines: no ssh of it ever runs."""
    if body.count("ExecStart") == 1:
        (tmp_path / "t.service.d").mkdir()
        (tmp_path / "t.service.d" / "x.conf").write_text("[Service]\nExecStart=/opt/b/ssh h\n")
    assert _unit(tmp_path, body) is None


def test_a_reset_in_a_drop_in_leaves_its_own_exec_start(tmp_path):
    (tmp_path / "t.service.d").mkdir()
    (tmp_path / "t.service.d" / "x.conf").write_text(
        "[Service]\nExecStart=\nExecStart=/opt/b/ssh h\n"
    )
    assert _unit(tmp_path, "ExecStart=/usr/bin/ssh -N h\n") == "/opt/b/ssh"


def test_an_unknown_escape_is_kept_as_written_as_systemd_s_relaxed_retry_does(tmp_path):
    r"""Round 2 of #128's review: systemd warns and keeps ``\q``; only the path must be safe."""
    assert _unit(tmp_path, "ExecStart=/b/ssh -N \\q h\n") == "/b/ssh"
    assert _unit(tmp_path, "ExecStart=/b/ssh -N h \\\n") == "/b/ssh"  # a trailing backslash


@pytest.mark.parametrize(
    "program",
    ["/x\\q/ssh", "/opt/[x]/ssh", "/opt/*/ssh", "/a\\x00/ssh", '"/a\\"b/ssh"', "/a\\x01/ssh"],
)
def test_a_program_path_systemd_refuses_fails_the_unit(tmp_path, program):
    """string_is_safe: no backslash, quote, glob or control character; the unit fails."""
    assert _unit(tmp_path, f"ExecStart=/a/ssh h\nExecStart={program} h\n") is None
    # with a `-` prefix the line is dropped instead, and the other one stays
    assert _unit(tmp_path, f"ExecStart=/a/ssh h\nExecStart=-{program} h\n") == "/a/ssh"


def test_a_dash_anywhere_in_the_prefix_drops_the_line(tmp_path):
    assert _unit(tmp_path, "ExecStart=/a/ssh h\nExecStart=@-/x\\q/ssh ssh h\n") == "/a/ssh"


def test_bytes_that_are_not_utf8_in_the_program_fail_the_unit(tmp_path):
    assert _unit(tmp_path, "ExecStart=/a/ssh h\nExecStart=/opt/\\xff/ssh h\n") is None


def test_a_quote_left_open(tmp_path):
    """systemd cannot split it: in a first word the rest is ignored, after one the unit fails."""
    assert _unit(tmp_path, "ExecStart=/a/ssh h\nExecStart='/b/ssh h\n") == "/a/ssh"
    assert _unit(tmp_path, "ExecStart=/a/ssh h\nExecStart=/b/ssh 'h\n") is None
    assert _unit(tmp_path, "ExecStart=/a/ssh h\nExecStart=-/b/ssh 'h\n") == "/a/ssh"
    assert _unit(tmp_path, "ExecStart=/a/ssh h ; '/b/ssh h\n") == "/a/ssh"


def test_a_home_with_a_quote_makes_the_program_unsafe(tmp_path):
    home = tmp_path / 'a"b'
    home.mkdir()
    f = home / "t.service"
    f.write_text("[Service]\nExecStart=%h/bin/ssh h\n")
    assert tunnel.installed_ssh(f, home=home) is None


def test_dollars_in_the_program_path_are_kept(tmp_path):
    assert _unit(tmp_path, "ExecStart=/opt/a$$b/ssh h\n") == "/opt/a$$b/ssh"


def test_a_lone_semicolon_separates_two_commands(tmp_path):
    """Two commands in one value: a simple unit with two is refused, as with two lines."""
    assert _unit(tmp_path, "ExecStart=/a/ssh h ; /b/ssh h\n") is None
    assert (
        _unit(tmp_path, "ExecStart=/a/ssh h \\; x\n") == "/a/ssh"
    )  # an escaped one is a word
    assert _unit(tmp_path, "ExecStart=/a/ssh h ;\n") == "/a/ssh"  # nothing after it


def test_a_comment_ending_in_a_backslash_does_not_swallow_the_next_line(tmp_path):
    body = "# old: \\\nExecStart=/opt/b/ssh -N h\n"
    assert _unit(tmp_path, body) == "/opt/b/ssh"


def test_specifiers_are_expanded_per_word_after_unescaping(tmp_path):
    """As ``config_parse_exec`` does: unquote and unescape a word, then expand its specifiers."""
    assert _unit(tmp_path, "ExecStart=/opt/\\x25h/ssh h\n") == f"/opt/{tmp_path}/ssh"
    assert _unit(tmp_path, "ExecStart=%h/bin/ssh h\n") == str(tmp_path / "bin/ssh")
    assert _unit(tmp_path, "ExecStart=/opt/%%h/ssh h\n") == "/opt/%h/ssh"
    spaced = tmp_path / "a b"
    spaced.mkdir()
    f = spaced / "t.service"
    f.write_text('[Service]\nExecStart="%h/bin/ssh" h\n')
    assert tunnel.installed_ssh(f, home=spaced) == str(spaced / "bin/ssh")
    f.write_text("[Service]\nExecStart=%h/bin/ssh h\n")
    assert tunnel.installed_ssh(f, home=spaced) == str(spaced / "bin/ssh")


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("action", ["status", "remove", "install"])
def test_root_never_runs_a_job_file_s_ssh_end_to_end(tmp_path, monkeypatch, action, platform):
    """#128: status, remove and a reinstall, as root, over a job that names a planted ssh."""
    planted = _an_ssh(tmp_path / "planted")
    kw = {"home": tmp_path, "platform": platform}
    tunnel.install_tunnel("h", 2222, run=FakeRun(), ssh=planted, **kw)  # the user's job
    monkeypatch.setattr(tunnel, "_trusts_job_files", lambda home=None: False)
    run = Far("")

    def own(name):  # root's PATH
        return "/usr/bin/ssh"

    if action == "status":
        tunnel.tunnel_status("h", 2222, run=run, which=own, **kw)
    elif action == "remove":
        tunnel.remove_tunnel("h", 2222, run=run, which=own, **kw)
    else:
        tunnel.install_tunnel("h", 2222, run=run, which=own, **kw)
    assert run.calls and not [c for c in run.calls if c[0] == planted]


def _ids(monkeypatch, ids, home_of):
    """This process as the user ids ``ids`` (real, effective, saved), whose home is ``home_of``."""
    import pwd

    monkeypatch.setattr(tunnel.os, "getresuid", lambda: ids, raising=False)
    monkeypatch.setattr(tunnel.os, "geteuid", lambda: ids[1], raising=False)
    monkeypatch.setattr(tunnel.os, "getuid", lambda: ids[0], raising=False)

    def getpwuid(uid):
        if home_of is None:
            raise KeyError(uid)
        return type("pw", (), {"pw_dir": str(home_of)})()

    monkeypatch.setattr(pwd, "getpwuid", getpwuid)


@pytest.mark.skipif(not hasattr(tunnel.os, "geteuid"), reason="no user ids on this platform")
@pytest.mark.parametrize(
    ("ids", "trusted"),
    [
        ((1000, 1000, 1000), True),
        ((0, 0, 0), False),  # root
        ((0, 1000, 1000), False),  # a real id of 0: a child can take root back
        ((1000, 1000, 0), False),  # a saved id of 0: so can this process
        ((1000, 0, 1000), False),
        ((1000, 1001, 1001), False),  # mixed ids
    ],
)
def test_a_job_file_is_trusted_only_by_one_plain_user(tmp_path, monkeypatch, ids, trusted):
    _ids(monkeypatch, ids, tmp_path)
    assert _TRUSTS_JOB_FILES(tmp_path) is trusted


@pytest.mark.skipif(not hasattr(tunnel.os, "geteuid"), reason="no user ids on this platform")
def test_a_job_file_in_a_home_that_is_not_the_users_is_not_trusted(tmp_path, monkeypatch):
    """``sudo -u other`` keeping the invoker's HOME: the invoker would choose other's ssh."""
    (tmp_path / "invoker").mkdir()
    (tmp_path / "other").mkdir()
    _ids(monkeypatch, (1001, 1001, 1001), tmp_path / "other")
    assert not _TRUSTS_JOB_FILES(tmp_path / "invoker")
    monkeypatch.setenv("HOME", str(tmp_path / "invoker"))
    assert not _TRUSTS_JOB_FILES()  # Path.home() is HOME
    (tmp_path / "link").symlink_to(tmp_path / "other")
    assert _TRUSTS_JOB_FILES(tmp_path / "link")  # the same folder by another name
    _ids(monkeypatch, (1001, 1001, 1001), None)  # no passwd entry: no home to trust
    assert not _TRUSTS_JOB_FILES(tmp_path / "other")


def _not_roots(path):
    """``path`` made another user's, when this test runs as root (else it is already)."""
    if tunnel.os.geteuid() == 0:
        tunnel.os.chown(path, 65534, 65534)
    return path


@pytest.mark.skipif(not hasattr(tunnel.os, "geteuid"), reason="no user ids on this platform")
def test_root_does_not_install_into_a_home_another_user_owns(tmp_path, monkeypatch):
    """#128: ``sudo`` without ``-H``: a link the user plants there would make root overwrite its target."""
    home = tmp_path / "home"
    home.mkdir()
    _not_roots(home)
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    run = FakeRun()
    for dry_run in (True, False):
        with pytest.raises(ValueError, match="owned by uid"):
            tunnel.install_tunnel(
                "h", 2222, home=home, platform="linux", run=run, dry_run=dry_run,
                which=lambda n: "/usr/bin/ssh",
            )  # fmt: skip
    assert run.calls == [] and not list(home.rglob("*.service"))


@pytest.mark.skipif(
    not hasattr(tunnel.os, "geteuid") or tunnel.os.geteuid() != 0, reason="needs root"
)
def test_root_installs_into_its_own_home(tmp_path):
    home = tmp_path / "root-home"
    home.mkdir(mode=0o700)
    out = tunnel.install_tunnel(
        "h", 2222, home=home, platform="linux", run=FakeRun(), which=lambda n: "/usr/bin/ssh"
    )
    assert out["files"]


def _AS_ROOT(test):
    """Run ``test`` only as root, with the real user id (conftest's plain user is not set)."""
    skip = pytest.mark.skipif(
        not hasattr(tunnel.os, "geteuid") or tunnel.os.geteuid() != 0, reason="needs root"
    )
    return pytest.mark.real_uid(skip(test))


@_AS_ROOT
def test_a_folder_others_can_write_without_the_sticky_bit_is_refused(tmp_path):
    loose = tmp_path / "loose"
    loose.mkdir()
    loose.chmod(0o777)
    with pytest.raises(ValueError, match="writable by others"):
        jobs.refuse_steerable_path(loose / "x" / "u.service")


@_AS_ROOT
def test_a_part_still_to_make_in_a_folder_others_can_write_is_refused_even_sticky(tmp_path):
    """Round 1 of #128's review: another user could make ``h`` first (a link) before root does."""
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    with pytest.raises(ValueError, match="does not exist yet"):
        jobs.refuse_steerable_path(shared / "h" / ".config" / "u.service")
    (shared / "h").mkdir()  # made by root: others cannot rename it (sticky)
    jobs.refuse_steerable_path(shared / "h" / ".config" / "u.service")


@_AS_ROOT
def test_a_user_s_link_inside_root_s_home_is_refused(tmp_path):
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    victim = tmp_path / "victim"
    victim.mkdir()
    link = home / ".config" / "systemd"
    link.symlink_to(victim)
    tunnel.os.lchown(link, 65534, 65534)
    with pytest.raises(ValueError, match="owned by uid 65534"):
        jobs.refuse_steerable_path(link / "u.service")


@_AS_ROOT
def test_root_s_link_into_a_user_s_folder_is_refused_by_where_it_resolves(tmp_path):
    users = tmp_path / "users"
    users.mkdir()
    tunnel.os.chown(users, 65534, 65534)
    home = tmp_path / "home"
    home.mkdir()
    (home / "units").symlink_to(users)  # root's own link
    with pytest.raises(ValueError, match="owned by uid 65534"):
        jobs.refuse_steerable_path(home / "units" / "u.service")


@_AS_ROOT
def test_a_dot_dot_path_is_checked_as_written_and_as_resolved(tmp_path):
    users = tmp_path / "users"
    (users / "sub").mkdir(parents=True)
    tunnel.os.chown(users, 65534, 65534)
    with pytest.raises(ValueError, match="owned by uid 65534"):
        jobs.refuse_steerable_path(users / "sub" / ".." / "u.service")


@pytest.mark.skipif(not hasattr(tunnel.os, "geteuid"), reason="no user ids on this platform")
def test_root_does_not_remove_through_a_home_another_user_owns(tmp_path, monkeypatch):
    kw = {"home": tmp_path / "home", "platform": "linux"}
    (tmp_path / "home").mkdir()
    tunnel.install_tunnel("h", 2222, run=FakeRun(), which=lambda n: "/usr/bin/ssh", **kw)
    _not_roots(tmp_path / "home")
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    run = FakeRun()
    for dry_run in (True, False):
        with pytest.raises(ValueError, match="owned by uid"):
            tunnel.remove_tunnel("h", 2222, run=run, dry_run=dry_run, **kw)
    assert run.calls == [] and list((tmp_path / "home").rglob("*.service"))


@pytest.mark.skipif(not hasattr(tunnel.os, "geteuid"), reason="no user ids on this platform")
def test_root_s_schedule_into_a_home_another_user_owns_is_a_refusal_not_a_traceback(
    tmp_path, monkeypatch, capsys
):
    from hatchway import install

    home = tmp_path / "home"
    home.mkdir()
    _not_roots(home)
    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    for dry_run in (True, False):
        with pytest.raises(ValueError, match="owned by uid"):
            install.install_schedule(
                every=300, dry_run=dry_run, use_whenthen=False, platform="linux", home=home,
                run=FakeRun(), which=lambda n: "/usr/bin/" + n,
            )  # fmt: skip


@_AS_ROOT
def test_a_link_that_leads_nowhere_is_a_refusal_not_a_traceback(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".config").symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="leads nowhere"):
        jobs.refuse_steerable_path(home / ".config" / "systemd" / "user" / "u.service")


def test_a_job_file_not_trusted_is_not_even_read_for_its_forward(tmp_path, monkeypatch):
    """Round 3 of #128's review: as root, `--status` read a planted FIFO and hung."""
    kw = {"home": tmp_path, "platform": "linux"}
    tunnel.install_tunnel("h", 2222, run=FakeRun(), which=lambda n: "/usr/bin/ssh", **kw)
    units = tunnel.tunnel_units("h", 2222, **kw)
    monkeypatch.setattr(tunnel, "_trusts_job_files", lambda home=None: False)

    def no_read(self, *a, **k):
        raise AssertionError(f"read {self}")

    monkeypatch.setattr(tunnel.Path, "read_text", no_read)
    assert tunnel._installed_forward(units, 2222, home=tmp_path) == (None, None)


@pytest.mark.skipif(not hasattr(tunnel.os, "geteuid"), reason="no user ids on this platform")
def test_root_s_schedule_in_another_home_never_runs_whenthen(tmp_path, monkeypatch):
    """Round 3: `python -m whenthen` from a user's folder, with its store in their HOME."""
    from hatchway import install

    monkeypatch.setattr(jobs, "effective_uid", lambda: 0)
    ran = []
    monkeypatch.setattr(install, "whenthen_available", lambda *a, **k: ran.append(1) or True)
    for use in (None, True):
        with pytest.raises(ValueError, match="not root's home"):
            install.install_schedule(every=300, use_whenthen=use, home=tmp_path, dry_run=True)
    assert ran == []
