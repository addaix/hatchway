"""A misspelt profile key is refused, naming the key and its table; a load refusal names its
file, and the CLI and the gate answer it in one line (hatchway#121)."""

import json
import re
from pathlib import Path

import pytest

from hatchway.__main__ import main
from hatchway.check import check_profile
from hatchway.config import ProfileError, Settings, load_profile
from hatchway.gate import REFUSED, gate
from hatchway.policy import Profile, decide

README = Path(__file__).parent.parent / "README.md"
GATED = {"rule": [{"match": ["w"], "argv": ["true"], "class": "w"}]}


def _flagged(**vf):
    return {
        "rule": [
            {"match": ["post"], "argv": ["echo"], "value_flags": [{"names": ["--body"], **vf}]}
        ]
    }


def test_a_class_with_require_flag_for_requires_flag_is_refused_not_left_ungated():
    # before: the class loaded with no gate, so `w` ran without its flag file
    with pytest.raises(
        ValueError,
        match=r"class 'w': unknown key 'require_flag' \(did you mean 'requires_flag'",
    ):
        Profile.from_dict({**GATED, "classes": {"w": {"require_flag": "allow-w"}}})
    gated = Profile.from_dict({**GATED, "classes": {"w": {"requires_flag": "allow-w"}}})
    assert not decide("w", gated, flags_present=frozenset()).allowed


def test_rejects_for_reject_on_a_value_flag_is_refused_not_ignored():
    # before: the reject list was ignored, so a body it meant to refuse was allowed
    bad = _flagged(free=True, rejects=[{"pattern": "secret", "reason": "no"}])
    with pytest.raises(
        ValueError,
        match=r"rule \['post'\] value flag \('--body',\): unknown key 'rejects' \(did you mean 'reject'",
    ):
        Profile.from_dict(bad)
    good = Profile.from_dict(
        _flagged(free=True, reject=[{"pattern": "secret", "reason": "no"}])
    )
    assert not decide("post --body 'a secret'", good).allowed


@pytest.mark.parametrize(
    ("d", "key", "table"),
    [
        (
            {"rule": [{"match": ["a"], "argv": ["true"], "value_flag": []}]},
            "value_flag",
            r"rule \['a'\]",
        ),
        (
            {"rule": [{"match": ["a"], "argv": ["true"], "positional_alsos": []}]},
            "positional_alsos",
            r"rule \['a'\]",
        ),
        (_flagged(alsos=["x"]), "alsos", r"value flag \('--body',\)"),
        (_flagged(reject=[{"pattern": "x", "reason": "y", "why": "z"}]), "why", "reject"),
        ({"rules": []}, "rules", "profile"),
        ({"snapshot": [{"request": "a", "file": "a.txt", "files": "b"}]}, "files", "snapshot"),
    ],
)
def test_every_table_refuses_a_key_it_does_not_know(d, key, table):
    with pytest.raises(ValueError, match=f"{table}.*unknown key '{key}'"):
        Profile.from_dict(d)


def test_a_value_flag_refusal_names_its_rule():
    with pytest.raises(
        ValueError,
        match=r"rule \['post'\] value flag \('--body',\): free must be true or false",
    ):
        Profile.from_dict(_flagged(free=0))


@pytest.mark.parametrize("file", ["../x", "a/b", "", 1, None])
def test_a_snapshot_file_must_be_a_plain_name(file):
    entry = {"request": "a"} if file is None else {"request": "a", "file": file}
    with pytest.raises(ValueError, match="file must be a plain file name"):
        Profile.from_dict({"snapshot": [entry]})


def _write(folder, name, body):
    path = folder / f"{name}.toml"
    path.write_text(body)
    return path


def test_a_refusal_in_a_base_names_the_base_file_not_the_child(tmp_path):
    base = _write(tmp_path, "base", '[classes.w]\nrequire_flag = "allow-w"\n')
    child = _write(tmp_path, "child", f'extends = "{base}"\n')
    with pytest.raises(
        ProfileError, match=f"^{re.escape(str(base))}: class 'w': unknown key 'require_flag'"
    ):
        load_profile(str(child))


def test_a_snapshot_table_is_refused_as_written_not_as_its_keys(tmp_path):
    base = _write(tmp_path, "base", "")
    child = _write(
        tmp_path, "child", f'extends = "{base}"\n[snapshot]\nrequest = "a"\nfile = "a.txt"\n'
    )
    with pytest.raises(
        ProfileError, match="snapshot must be a list of tables, got {'request'"
    ):
        load_profile(str(child))


@pytest.mark.parametrize(
    ("line", "what"),
    [
        ("classes = []", r"\[classes\] must be a table of tables"),
        ("extends = 1", "extends must be a list of names"),
        ('drop = "abc"', "drop must be a list of tool names"),
        ("drop = [1]", "drop must be a list of tool names"),
        ('clases = { w = { requires_flag = "f" } }', "unknown key 'clases'"),
    ],
)
def test_a_wrong_type_or_key_at_the_top_is_a_profile_error_not_a_type_error(
    tmp_path, line, what
):
    base = _write(tmp_path, "base", "")
    body = line if line.startswith("extends") else f'extends = "{base}"\n{line}'
    child = _write(tmp_path, "child", body + "\n")
    with pytest.raises(ProfileError, match=f"^{re.escape(str(child))}: .*{what}"):
        load_profile(str(child))


def test_the_readme_narrow_example_loads_against_the_rule_it_narrows(tmp_path):
    # read_issue as the claude-ai profile has it: a number, and the repository in --repo
    base = _write(
        tmp_path,
        "claude-ai",
        '[[rule]]\nmatch = ["gh", "issue", "view"]\ntool = "read_issue"\nargv = ["gh", "issue", "view"]\n'
        'value_flags = [{ names = ["--repo", "-R"], pattern = "[A-Za-z0-9-]+/[A-Za-z0-9_.-]+" }]\n'
        'min_positional = 1\nmax_positional = 1\npositional_pattern = "[0-9]{1,7}"\n',
    )
    # the example as the README shows it, its `extends` pointed at the base above
    section = README.read_text().split("## Narrowing a rule", 1)[1]
    example = section.split("```toml\n", 1)[1].split("```", 1)[0]
    assert example.startswith('extends = "claude-ai"\n')
    readme = example.replace('"claude-ai"', f'"{base}"', 1)
    mine = load_profile(str(_write(tmp_path, "mine", readme)))
    assert decide("gh issue view 12 --repo myorg/x", mine).allowed
    assert not decide("gh issue view 12 --repo other/x", mine).allowed


def test_check_profile_reports_a_misspelt_key(tmp_path):
    path = _write(tmp_path, "mine", '[classes.w]\nrequire_flag = "allow-w"\n')
    found = check_profile(str(path))
    assert any(f.kind == "invalid" and "require_flag" in f.message for f in found)


@pytest.fixture
def bad_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    return _write(tmp_path, "bad", '[classes.w]\nrequire_flag = "allow-w"\n')


@pytest.mark.parametrize("argv", [["check", "w"], ["help"], ["gate", "--request", "w"]])
def test_the_cli_answers_a_refused_profile_in_one_line(bad_profile, capsys, argv):
    assert main([*argv, "--profile", str(bad_profile)]) in (2, REFUSED)
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "Traceback" not in err
    assert "does not load" in err if argv[0] == "gate" else "require_flag" in err


def test_the_cli_names_the_file(bad_profile, capsys):
    assert main(["check", "w", "--profile", str(bad_profile)]) == 2
    assert f"hatchway: {bad_profile}: class 'w': unknown key" in capsys.readouterr().err


def test_the_gate_refuses_without_telling_the_agent_the_path_and_logs_why(tmp_path, capfd):
    path = _write(tmp_path, "bad", '[classes.w]\nrequire_flag = "allow-w"\n')
    settings = Settings(config_dir=tmp_path / "cfg", data_dir=tmp_path / "data")
    assert gate("w", profile=str(path), settings=settings) == REFUSED
    err = capfd.readouterr().err
    assert "does not load" in err and str(tmp_path) not in err
    record = json.loads((settings.data_dir / "calls.jsonl").read_text().splitlines()[-1])
    assert record["decision"] == "refused" and "require_flag" in record["reason"]


def test_a_missing_base_is_named_under_the_file_that_extends_it(tmp_path):
    child = _write(tmp_path, "child", 'extends = "no-such-profile-x"\n')
    with pytest.raises(
        ProfileError, match=f"^{re.escape(str(child))}: extends 'no-such-profile-x'"
    ):
        load_profile(str(child))


@pytest.mark.parametrize("argv", [["help"], ["gate", "--request", "w"]])
def test_a_missing_profile_is_one_line_too(tmp_path, monkeypatch, capsys, argv):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(tmp_path / "data"))
    child = _write(tmp_path, "child", 'extends = "claude-a"\n')  # a typo in the base's name
    assert main([*argv, "--profile", str(child)]) in (2, REFUSED)
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "Traceback" not in err


@pytest.mark.parametrize("names", [1, [["--body"]], [1]])
def test_a_narrowed_value_flag_s_names_are_checked_for_their_type(tmp_path, names):
    base = _write(
        tmp_path,
        "base",
        '[[rule]]\nmatch = ["post"]\ntool = "post"\nargv = ["echo"]\n'
        'value_flags = [{ names = ["--body"], pattern = "[a-z]+" }]\n',
    )
    child = _write(
        tmp_path,
        "child",
        f'extends = "{base}"\n[[narrow]]\ntool = "post"\n'
        f'[[narrow.value_flags]]\nnames = {json.dumps(names)}\npattern = "a+"\n',
    )
    with pytest.raises(ProfileError, match="names must be a list of strings"):
        load_profile(str(child))


@pytest.mark.parametrize("value_flags", ["1", '"x"'])
def test_a_narrow_s_value_flags_must_be_tables_and_say_where(tmp_path, value_flags):
    base = _write(
        tmp_path, "base", '[[rule]]\nmatch = ["post"]\ntool = "post"\nargv = ["echo"]\n'
    )
    child = _write(
        tmp_path,
        "child",
        f'extends = "{base}"\n[[narrow]]\ntool = "post"\nvalue_flags = {value_flags}\n',
    )
    with pytest.raises(
        ProfileError, match=r"\[\[narrow\]\] 'post': value_flags must be a list"
    ):
        load_profile(str(child))


def test_a_missing_profile_is_named_once(tmp_path, monkeypatch):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg" / "profiles" / "dirx.toml").mkdir(parents=True)
    with pytest.raises(ProfileError) as e:
        load_profile("no-such-x")
    assert str(e.value).count("no-such-x") == 1 and "dirx" not in str(e.value)
