"""The gate runs what is allowed without a shell, refuses the rest, and logs both;
authorize keeps every other authorized_keys line and is idempotent."""

import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

from hatchway import Profile, Settings, authorize, gate, revoke
from hatchway.install import key_line

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4f test-agent"


@pytest.fixture
def settings(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "fake"
    tool.write_text('#!/bin/sh\necho "ran:$*"\n')
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    return Settings(
        path=[str(bin_dir)], config_dir=tmp_path / "cfg", data_dir=tmp_path / "data"
    )


PROFILE = Profile.from_dict(
    {
        "rule": [
            {
                "match": ["fake"],
                "argv": ["fake", "fixed"],
                "flags": ["-q"],
                "max_positional": 1,
            }
        ]
    }
)


def test_allowed_runs_without_shell(settings, capfd):
    assert gate("fake -q 'a b'", profile=PROFILE, settings=settings) != 0  # space: not a name
    assert gate("fake -q name", profile=PROFILE, settings=settings) == 0
    assert "ran:fixed -q -- name" in capfd.readouterr().out


def test_refused_and_logged(settings, capfd, monkeypatch):
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "fake; id")
    assert gate(profile=PROFILE, settings=settings, agent="muse") == 126
    assert "refused" in capfd.readouterr().err
    calls = [
        json.loads(x) for x in (settings.data_dir / "calls.jsonl").read_text().splitlines()
    ]
    assert calls[-1]["agent"] == "muse" and calls[-1]["decision"] == "refused"


def test_key_line_rejects_option_injection():
    with pytest.raises(ValueError):
        key_line('ssh-ed25519 AAAA x\ncommand="sh"', agent="muse", binary="/b/hatchway")
    with pytest.raises(ValueError):
        key_line('command="sh" ' + KEY, agent="muse", binary="/b/hatchway")
    with pytest.raises(ValueError):
        key_line(KEY, agent="Muse; rm", binary="/b/hatchway")


def test_authorize_idempotent_and_keeps_lines(tmp_path, settings, monkeypatch):
    monkeypatch.setattr("hatchway.install.hatchway_bin", lambda: "/b/hatchway")
    ak = tmp_path / "authorized_keys"
    ak.write_text("ssh-ed25519 AAAAexisting me@laptop\n")
    assert (
        authorize(KEY, agent="muse", authorized_keys=ak, settings=settings)["action"]
        == "added"
    )
    assert (
        authorize(KEY, agent="muse", authorized_keys=ak, settings=settings)["action"] == "ok"
    )
    text = ak.read_text()
    assert "AAAAexisting" in text and text.count("gMEBQYHCAkK") == 1 and "restrict" in text
    assert oct(os.stat(ak).st_mode)[-3:] == "600"
    assert (
        authorize(KEY, agent="muse", profile="x", authorized_keys=ak, settings=settings)[
            "action"
        ]
        == "conflict"
    )
    assert revoke("muse", authorized_keys=ak, settings=settings)["removed"] == 1
    assert ak.read_text() == "ssh-ed25519 AAAAexisting me@laptop\n"
    assert list((settings.data_dir / "backups").iterdir())


def test_write_config_and_self_test(tmp_path):
    from hatchway.install import self_test, write_config

    s = Settings(config_dir=tmp_path / "cfg", data_dir=tmp_path / "data")
    res = write_config(tools=("sh",), settings=s)
    assert res["action"] == "written" and res["path_dirs"]
    assert write_config(tools=("sh",), settings=s)["action"] == "ok"
    test = self_test(settings=s)
    assert test["ok"], test


def test_log_cannot_be_forged(settings):
    gate('fake \u2028{"decision": "allowed"}', profile=PROFILE, settings=settings)
    raw = (settings.data_dir / "calls.jsonl").read_bytes()
    assert raw.isascii() and raw.count(b"\n") == 1


class _Clock:
    """A clock that only moves when the code sleeps: no test waits for real."""

    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def test_a_held_lock_is_waited_for_up_to_the_bound_then_busy(settings):
    from hatchway.gate import _one_at_a_time

    held = _one_at_a_time("muse", settings)
    clock = _Clock()
    try:
        assert _one_at_a_time("muse", settings, wait=2, clock=clock, sleep=clock.sleep) is None
        assert 1.9 <= sum(clock.slept) <= 2.2  # it queued for the bound
        assert _one_at_a_time("other", settings) is not None  # other agents are not held up
    finally:
        os.close(held)


def test_a_lock_freed_during_the_wait_is_taken(settings):
    from hatchway.gate import _one_at_a_time

    held = _one_at_a_time("muse", settings)
    clock = _Clock()

    def sleep(seconds):
        clock.sleep(seconds)
        if len(clock.slept) == 3:
            os.close(held)  # the call ahead ends

    got = _one_at_a_time("muse", settings, wait=10, clock=clock, sleep=sleep)
    assert got is not None and len(clock.slept) == 3
    os.close(got)


def test_a_zero_wait_refuses_without_sleeping(settings):
    from hatchway.gate import _one_at_a_time

    held = _one_at_a_time("muse", settings)
    clock = _Clock()
    try:
        assert _one_at_a_time("muse", settings, wait=0, clock=clock, sleep=clock.sleep) is None
        assert clock.slept == []
    finally:
        os.close(held)


def test_only_busy_queue_calls_wait_and_the_next_is_refused_at_once(settings):
    from hatchway.gate import _one_at_a_time, _waiting_place

    settings.busy_queue = 2
    held = _one_at_a_time("muse", settings)
    places = [_waiting_place("muse", settings) for _ in range(2)]
    clock = _Clock()
    try:
        assert None not in places and _waiting_place("muse", settings) is None
        assert (
            _one_at_a_time("muse", settings, wait=30, clock=clock, sleep=clock.sleep) is None
        )
        assert clock.slept == []  # no place to wait in: refused without waiting
        os.close(places.pop())
        assert _waiting_place("muse", settings) is not None  # a place was freed
    finally:
        for fd in [held, *places]:
            os.close(fd)


def test_gate_answers_busy_when_the_lock_is_held_past_the_bound(settings, capfd):
    from hatchway.gate import _one_at_a_time

    settings.busy_wait = 0
    held = _one_at_a_time("muse", settings)
    try:
        assert gate("fake -q", profile=PROFILE, settings=settings, agent="muse") == 75
        assert gate("fake -q", profile=PROFILE, settings=settings, agent="other") == 0
        assert "busy" in capfd.readouterr().err
        record = json.loads((settings.data_dir / "calls.jsonl").read_text().splitlines()[0])
        assert record["decision"] == "busy" and record["status"] == 75
    finally:
        os.close(held)


def test_concurrent_calls_take_turns_instead_of_being_refused(settings):
    """Two calls arrive while a third holds the lock: both queue behind it and both run."""
    from hatchway.gate import _one_at_a_time

    settings.busy_wait = 20
    held = _one_at_a_time("muse", settings)
    results = []
    threads = [
        threading.Thread(
            target=lambda: results.append(
                gate("fake -q", profile=PROFILE, settings=settings, agent="muse")
            )
        )
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    deadline = time.monotonic() + 15
    waiting = lambda: len(list(settings.data_dir.glob(".wait-muse-*")))
    while waiting() < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert results == [] and waiting() == 2  # both are queued, none refused
    os.close(held)
    for t in threads:
        t.join(timeout=30)
    assert results == [0, 0]
    ends = [
        json.loads(x) for x in (settings.data_dir / "calls.jsonl").read_text().splitlines()
    ]
    assert [x["status"] for x in ends if x.get("phase") == "end"] == [0, 0]
    assert any(x.get("waited", 0) > 0 for x in ends if x.get("phase") == "start")


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), -1, 301, "30", True, None])
def test_a_bad_busy_wait_is_refused_with_its_name(bad):
    with pytest.raises(ValueError, match="busy_wait"):
        Settings.from_mapping({"busy_wait": bad})


def test_the_wait_and_queue_are_settings():
    s = Settings.from_mapping({"busy_wait": 5, "busy_queue": 2})
    assert (s.busy_wait, s.busy_queue) == (5, 2)
    d = Settings.from_mapping({})
    assert (d.busy_wait, d.busy_queue) == (30, 4)
    with pytest.raises(ValueError, match="busy_queue"):
        Settings.from_mapping({"busy_queue": 65})


def test_child_env_is_an_allowlist(settings, monkeypatch):
    from hatchway.gate import command_env

    monkeypatch.setenv("LC_EVIL", "x")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/x.so")
    env = command_env(settings)
    assert "LC_EVIL" not in env and "LD_PRELOAD" not in env
    assert env["PATH"].startswith(settings.path[0])


def test_from_option_injection():
    with pytest.raises(ValueError):
        key_line(KEY, agent="muse", binary="/b/hatchway", from_='1.2.3.4",command="/bin/sh')


def test_authorize_through_symlink(tmp_path, settings, monkeypatch):
    monkeypatch.setattr("hatchway.install.hatchway_bin", lambda: "/b/hatchway")
    real = tmp_path / "dotfiles" / "authorized_keys"
    real.parent.mkdir()
    real.write_text("ssh-ed25519 AAAAexisting me\n")
    link = tmp_path / "ak"
    link.symlink_to(real)
    authorize(KEY, agent="muse", authorized_keys=link, settings=settings)
    assert link.is_symlink() and "gMEBQYHCAkK" in real.read_text()


# ---------------------------------------------------- where the key may connect from


def test_from_is_one_address_unless_the_range_is_asked_for():
    from hatchway.install import TAILNET_FROM, from_warning, resolve_from

    assert resolve_from("100.101.102.103") == "100.101.102.103"
    assert resolve_from("tailnet") == TAILNET_FROM
    assert (
        from_warning("100.101.102.103") == ""
        and from_warning("100.101.102.103,100.101.102.104") == ""
    )
    assert "whole tailnet" in from_warning(TAILNET_FROM)
    assert "whole tailnet" in from_warning("100.101.102.103,100.64.0.0/10")
    assert "any address" in from_warning(None)
    assert "wildcard" in from_warning("*")
    assert from_warning("100.101.102.103,!100.101.102.9") == ""
    for wide in (
        "0.0.0.0/0",
        "::/0",
        "100.0.0.0/8",
        "100.64.0.0/11",
        "100.*",
        "FD7A:115C:A1E0::/48",
    ):
        assert from_warning(wide), wide


def test_authorize_warns_when_from_is_wider_than_a_machine(tmp_path, settings, monkeypatch):
    monkeypatch.setattr("hatchway.install.hatchway_bin", lambda: "/b/hatchway")
    ak = tmp_path / "authorized_keys"
    one = authorize(
        KEY, agent="muse", from_="100.101.102.103", authorized_keys=ak, settings=settings
    )
    assert "warnings" not in one and 'from="100.101.102.103"' in one["line"]
    wide = authorize(KEY, agent="muse", replace=True, authorized_keys=ak, settings=settings)
    assert wide["action"] == "replaced" and "whole tailnet" in wide["warnings"][0]
    nowhere = authorize(
        KEY, agent="muse", from_=None, replace=True, authorized_keys=ak, settings=settings
    )
    assert "any address" in nowhere["warnings"][0]


def test_check_keys_names_the_lines_any_tailnet_node_may_use(tmp_path, settings, monkeypatch):
    from hatchway.install import check_keys

    monkeypatch.setattr("hatchway.install.hatchway_bin", lambda: "/b/hatchway")
    ak = tmp_path / "authorized_keys"
    ak.write_text("ssh-ed25519 AAAAother me@laptop\n")
    other = KEY.replace("gMEBQYHCAkK", "gMEBQYHCAkL")
    authorize(
        KEY, agent="narrow", from_="100.101.102.103", authorized_keys=ak, settings=settings
    )
    authorize(
        other,
        agent="wide",
        from_="100.64.0.0/10,fd7a:115c:a1e0::/48",
        authorized_keys=ak,
        settings=settings,
    )
    third = KEY.replace("gMEBQYHCAkK", "gMEBQYHCAkM")
    authorize(third, agent="open", from_=None, authorized_keys=ak, settings=settings)
    found = check_keys(ak)
    assert [(f["agent"], f["line"]) for f in found] == [("wide", 3), ("open", 4)]
    assert check_keys(tmp_path / "missing") == []


def test_the_command_line_asks_where_the_key_may_connect_from(
    tmp_path, settings, monkeypatch, capsys
):
    from hatchway.__main__ import main

    monkeypatch.setattr("hatchway.install.hatchway_bin", lambda: "/b/hatchway")
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(settings.config_dir))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(settings.data_dir))
    ak = str(tmp_path / "authorized_keys")
    base = ["authorize", KEY, "--agent", "muse", "--authorized-keys", ak, "--dry-run"]
    assert main(base) == 2 and "--from" in capsys.readouterr().err
    assert main([*base, "--from", "100.101.102.103"]) == 0
    assert 'from=\\"100.101.102.103\\"' in capsys.readouterr().out
    assert main([*base, "--from", "tailnet"]) == 0
    assert "whole tailnet" in capsys.readouterr().out
    assert main([*base, "--anywhere"]) == 0
    assert main(["check-keys", "--authorized-keys", ak, "--strict"]) == 0


def test_a_waiter_whose_client_hung_up_does_not_run(settings):
    from hatchway.gate import ClientGone, _one_at_a_time

    held = _one_at_a_time("muse", settings)
    clock = _Clock()

    def sleep(seconds):
        clock.sleep(seconds)
        if len(clock.slept) == 2:
            os.close(held)  # the call ahead ends in the same moment the client leaves

    with pytest.raises(ClientGone):
        _one_at_a_time(
            "muse",
            settings,
            wait=10,
            clock=clock,
            sleep=sleep,
            gone=lambda: len(clock.slept) >= 2,
        )
    got = _one_at_a_time("muse", settings, wait=0)
    assert got is not None  # the lock was not left held by the dropped waiter
    os.close(got)


def test_gate_drops_a_call_whose_client_is_gone_without_running_it(
    settings, monkeypatch, capfd
):
    import importlib

    g = importlib.import_module("hatchway.gate")

    ran = []
    monkeypatch.setattr(g, "run_decision", lambda *a, **k: ran.append(1) or 0)
    monkeypatch.setattr(g, "client_gone", lambda **k: True)
    held = g._one_at_a_time("muse", settings)
    settings.busy_wait = 5
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    try:
        assert gate("fake -q", profile=PROFILE, settings=settings, agent="muse") == 75
    finally:
        os.close(held)
    assert (
        ran == [] and capfd.readouterr().err == ""
    )  # nothing run, nothing written to a dead pipe
    last = json.loads((settings.data_dir / "calls.jsonl").read_text().splitlines()[-1])
    assert last["decision"] == "dropped"


def test_client_gone_sees_a_closed_reader_and_ignores_files(tmp_path):
    from hatchway.gate import client_gone

    r, w = os.pipe()
    assert client_gone(fds=(w,)) is False
    os.close(r)
    assert client_gone(fds=(w,)) is True
    os.close(w)
    with open(tmp_path / "f", "w") as f:
        assert client_gone(fds=(f.fileno(),)) is False
    assert client_gone(fds=(9999,)) is False


@pytest.mark.parametrize("from_", ["0/0", "0/1", "1.2.3.4,0/0", "1.2.3", "bad.cafe"])
def test_key_line_refuses_a_from_entry_sshd_may_read_wider(from_):
    """sshd reads short forms Python refuses (`0/0` is 0.0.0.0/0): such an entry would
    open the key to every address without the width warning, so it is refused."""
    with pytest.raises(ValueError, match="0/0"):
        key_line(KEY, agent="muse", binary="/b/hatchway", from_=from_)


def test_key_line_keeps_addresses_networks_patterns_and_negations():
    line = key_line(
        KEY, agent="muse", binary="/b/hatchway", from_="100.1.2.3,!10.0.0.0/8,100.*,fd7a::1"
    )
    assert 'from="100.1.2.3,!10.0.0.0/8,100.*,fd7a::1"' in line


WITHHOLDING = Profile.from_dict(
    {
        "rule": [
            {
                "match": ["fake", "find"],
                "argv": ["fake", "find"],
                "max_positional": 1,
                "positional_pattern": "[a-z]{1,20}",
                "withhold": True,
            },
            {"match": ["fake", "list"], "argv": ["fake", "list"], "max_positional": 1},
        ]
    }
)


def _log(settings):
    return [
        json.loads(x) for x in (settings.data_dir / "calls.jsonl").read_text().splitlines()
    ]


def test_a_withholding_rule_logs_its_words_never_its_arguments(settings, capfd):
    assert gate("fake find secretword", profile=WITHHOLDING, settings=settings) == 0
    assert "ran:find -- secretword" in capfd.readouterr().out
    assert gate("fake find NOT-ALLOWED", profile=WITHHOLDING, settings=settings) == 126
    # a word the refusal reason quotes cut short (and in its own spelling): no substitution
    # of the request's words would catch it
    assert (
        gate("fake find whereisada" + "x" * 50, profile=WITHHOLDING, settings=settings) == 126
    )
    assert gate("fake list visible", profile=WITHHOLDING, settings=settings) == 0
    log = _log(settings)
    text = json.dumps(log)
    assert "secretword" not in text and "NOT-ALLOWED" not in text
    assert "whereisada" not in text
    ran, refused, quoted, other = [r for r in log if r.get("phase") != "start"]
    assert quoted["decision"] == "refused" and "withheld" in quoted["reason"]
    assert ran["request"] == "fake find [arguments withheld: 20 chars]"
    assert ran["argv"] == ["fake", "find", "[withheld]"] and ran["decision"] == "allowed"
    assert refused["decision"] == "refused" and refused["request"].startswith(
        "fake find [arguments withheld"
    )
    assert other["request"] == "fake list visible"  # the other rule logs as before


def test_withhold_must_be_a_real_boolean():
    with pytest.raises(ValueError, match="withhold"):
        Profile.from_dict({"rule": [{"match": ["a"], "argv": ["a"], "withhold": "false"}]})


def test_a_tool_folder_with_any_name_gives_a_config_that_loads(tmp_path, monkeypatch):
    from hatchway.config import load_settings
    from hatchway.install import write_config

    names = ["o'brien", 'a"b', "back\\slash", "caf\u00e9 \U0001f600", "del\x7f"]
    folders = [tmp_path / name for name in names]
    for i, folder in enumerate(folders):
        folder.mkdir()
        (folder / f"tool{i}").write_text("#!/bin/sh\n")
        (folder / f"tool{i}").chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, folders)))
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    tools = tuple(f"tool{i}" for i in range(len(folders)))
    assert write_config(tools=tools)["missing"] == []
    assert load_settings().path == list(map(str, folders))


@pytest.mark.skipif(sys.platform != "linux", reason="a name that is not UTF-8 needs Linux")
def test_a_tool_folder_that_toml_cannot_name_leaves_no_config(tmp_path, monkeypatch):
    from hatchway.config import UnitNotWritten
    from hatchway.install import write_config

    folder = os.fsdecode(os.fsencode(tmp_path) + b"/bin\xff")
    os.mkdir(folder)
    tool = Path(folder, "tool")
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", folder)
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    with pytest.raises(UnitNotWritten, match=r"config\.toml cannot be written: .*bin.udcff"):
        write_config(tools=("tool",))
    assert list((tmp_path / "cfg").iterdir()) == []


def test_a_config_that_cannot_be_written_is_said(tmp_path, monkeypatch):
    from hatchway.config import UnitNotWritten
    from hatchway.install import write_config

    (tmp_path / "file").write_text("")
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "file" / "cfg"))
    with pytest.raises(UnitNotWritten, match=r"config\.toml cannot be written: \w"):
        write_config(tools=("sh",))
