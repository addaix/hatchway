"""What the owner's commands say, and leave with, when something is not as it should be."""

import json
import re
import sys
from pathlib import Path

import pytest

from hatchway import install
from hatchway.__main__ import main


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "cfg").mkdir()
    return tmp_path


@pytest.mark.parametrize(
    "result, status",
    [
        ({"scheduler": "whenthen", "error": {"error": "no such intent"}}, 1),
        ({"scheduler": "launchd/systemd", "error": "refused", "restored": True}, 1),
        ({"scheduler": "whenthen", "job": "hatchway-snapshot", "echo": "every 5m"}, 0),
        ({"files": ["/x.timer"], "loaded": "systemd --user x.timer"}, 0),
    ],
)
def test_schedule_leaves_with_whether_it_was_installed(
    box, monkeypatch, capsys, result, status
):
    monkeypatch.setattr(install, "install_schedule", lambda **kw: result)
    assert main(["schedule"]) == status
    assert json.loads(capsys.readouterr().out) == result


def test_a_schedule_nothing_runs_is_not_an_installed_one(box, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(box / "nothing"))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(install, "hatchway_bin", lambda: "/opt/hatchway")
    assert main(["schedule", "--no-whenthen"]) == 1
    said = json.loads(capsys.readouterr().out)
    assert "add to cron: */5 * * * * /opt/hatchway snapshot" in said["loaded"]
    assert all(Path(f).is_file() for f in said["files"])


@pytest.mark.parametrize(
    "config, why",
    [
        (b"timeout =\n", "TOMLDecodeError"),
        (b"timeout = 0\n", "timeout must be a number from 1"),
        (b'path = "/opt/bin"\n', "path must be a list of strings, got '/opt/bin'"),
        (b'[dispatch]\nroots = "/srv"\n', "[dispatch] roots must be a list of strings"),
        (b'mcp = "flag"\n', "[mcp] must be a table, got 'flag'"),
        (b"profile = 5\n", "profile must be a string, got 5"),
        (b"[snapshot]\nto = 5\n", "[snapshot] to must be a string, got 5"),
        (b'profile = "caf\xe9"\n', "UnicodeDecodeError"),
    ],
)
@pytest.mark.parametrize("command", [["check-profile"], ["profiles"], ["snapshot"], ["log"]])
def test_a_config_that_does_not_load_is_one_line_naming_the_file(
    box, capsys, command, config, why
):
    path = box / "cfg" / "config.toml"
    path.write_bytes(config)
    assert main(command) == 2
    said = capsys.readouterr()
    assert said.out == "" and len(said.err.splitlines()) == 1
    assert said.err.startswith(f"hatchway: {path} does not load: ") and why in said.err


def test_the_readme_s_mcp_commands_are_ones_the_parser_takes(box, monkeypatch):
    """Each ``hatchway mcp`` line of the README starts a server or lists its tools."""
    pytest.importorskip("fastmcp")
    from hatchway import mcp

    served = []

    class Server:
        def run(self, **kw):
            served.append(kw)

    monkeypatch.setattr(mcp, "mk_server", lambda *a, **kw: Server())
    readme = (Path(__file__).parent.parent / "README.md").read_text()
    lines = re.findall(r"^hatchway mcp (.*?)\s+#", readme, re.MULTILINE)
    assert len(lines) == 3
    for line in lines:  # the profile is another package's: a bundled one stands in
        assert main(["mcp", *line.replace("claude-ai", "listening").split()]) == 0, line
    assert {"transport": "streamable-http", "host": "127.0.0.1", "port": 8799} in served


def _one_line(capsys):
    said = capsys.readouterr()
    assert said.out == "" and len(said.err.splitlines()) == 1
    return said.err


@pytest.mark.parametrize("variable", ["HATCHWAY_CONFIG_DIR", "HATCHWAY_DATA_DIR"])
def test_a_folder_in_the_home_of_nobody_is_one_line(box, monkeypatch, capsys, variable):
    monkeypatch.setenv(variable, "~nosuchuser/x")
    assert main(["log"]) == 2
    assert f"{variable} is '~nosuchuser/x'" in _one_line(capsys)
    assert main(["gate", "--request", "help"]) == 126  # and the gate refuses, in one line
    assert "config.toml does not load" in _one_line(capsys)
    data = box / (
        "data" if variable == "HATCHWAY_CONFIG_DIR" else "home/.local/share/hatchway"
    )
    logged = json.loads((data / "calls.jsonl").read_text())
    assert logged["decision"] == "refused" and variable in logged["reason"]


@pytest.mark.parametrize("given", [(), ("CONFIG",), ("DATA",)])
def test_without_a_home_the_gate_refuses_in_one_line(box, monkeypatch, capsys, given):
    def nobody(uid):
        raise KeyError(uid)

    monkeypatch.setattr("pwd.getpwuid", nobody)
    monkeypatch.delenv("HOME")
    for one in {"CONFIG", "DATA"} - set(given):
        monkeypatch.delenv(f"HATCHWAY_{one}_DIR")
    monkeypatch.chdir(box)
    before = sorted(box.rglob("*"))
    assert main(["gate", "--request", "help"]) == 126
    assert "config.toml does not load" in _one_line(capsys)
    assert (box / "data" / "calls.jsonl").exists() == ("DATA" in given)
    if "DATA" not in given:
        assert sorted(box.rglob("*")) == before
    assert main(["log"]) == 2
    assert "is not set, so it is '~/" in _one_line(capsys)


def test_a_config_that_is_no_file_is_said(box, capsys):
    path = box / "cfg" / "config.toml"
    path.symlink_to(box / "nowhere.toml")
    assert main(["log"]) == 2
    assert "config.toml is a link that leads to no file" in _one_line(capsys)
    path.rename(box / "aside")
    path.mkdir()
    assert main(["log"]) == 2
    assert "config.toml is a folder" in _one_line(capsys)


@pytest.mark.parametrize(
    "config",
    [
        '[trees."a\\nb"]\nroots = {}\n',
        '[trees.files]\nroots = { "a\\nb" = 5 }\n',
        '[trees.files]\nroots = { "a\\nb" = "not/absolute" }\n',
    ],
)
def test_a_name_with_a_line_break_is_shown_on_one_line(box, capsys, config):
    (box / "cfg" / "config.toml").write_text(config)
    assert main(["log"]) == 2
    assert r"a\nb" in _one_line(capsys)
