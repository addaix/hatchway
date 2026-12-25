"""What the owner's commands say, and leave with, when something is not as it should be."""

import json
import re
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


@pytest.mark.parametrize(
    "config, why",
    [
        (b"timeout =\n", "TOMLDecodeError"),
        (b"timeout = 0\n", "timeout must be a number from 1"),
        (b'path = "/opt/bin"\n', "path must be a list of strings, got '/opt/bin'"),
        (b'[dispatch]\nroots = "/srv"\n', "[dispatch] roots must be a list of strings"),
        (b'mcp = "flag"\n', "AttributeError"),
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
