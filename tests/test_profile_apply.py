"""``hatchway profile apply``: merge a patch like ``extends`` does, prove it, restore on a mismatch."""

import json
import os
import tomllib
from pathlib import Path

import pytest

from hatchway import Settings
from hatchway.__main__ import main
from hatchway.apply import PatchError, apply_patch, merge_text, read_requests

BASE = """\
[[rule]]
match = ["tool", "one"]
argv = ["tool", "one"]
max_positional = 1
positional_pattern = "alpha|beta"
class = "read"

[[rule]]
match = ["tool", "two"]
argv = ["tool", "two"]
help = \"\"\"
a help text with a line that looks like a table:
[[rule]]
\"\"\"
"""

WIDEN = """\
# widen tool one
[[rule]]
match = ["tool", "one"]
argv = ["tool", "one"]
max_positional = 1
positional_pattern = "alpha|beta|gamma"
class = "read"
"""

NEW_GATED = """\
[classes.write]
requires_flag = "allow-write"

[[rule]]
match = ["tool", "three"]
argv = ["tool", "three"]
class = "write"
"""


@pytest.fixture
def settings(tmp_path):
    cfg = tmp_path / "cfg"
    (cfg / "profiles").mkdir(parents=True)
    (cfg / "profiles" / "mine.toml").write_text(BASE)
    return Settings(profile="mine", config_dir=cfg, data_dir=tmp_path / "data")


def _write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_a_rule_replaces_the_one_with_the_same_match_and_everything_else_is_kept():
    new, report = merge_text(BASE, WIDEN)
    assert report == {"replaced": ["tool one"], "added": []}
    assert (
        new.count("[[rule]]") == 3
    )  # two kept (one's help text holds a fake header) + the replacement
    assert "alpha|beta|gamma" in new and 'positional_pattern = "alpha|beta"\n' not in new
    assert "a help text with a line that looks like a table:\n[[rule]]\n" in new
    assert tomllib.loads(new)["rule"][-1]["positional_pattern"] == "alpha|beta|gamma"


def test_new_rules_and_class_tables_are_added():
    new, report = merge_text(BASE, NEW_GATED)
    assert report == {"replaced": [], "added": ["classes.write", "tool three"]}
    assert tomllib.loads(new)["classes"]["write"]["requires_flag"] == "allow-write"


@pytest.mark.parametrize(
    "patch",
    [
        "drop = ['x']\n[[rule]]\nmatch = ['a']\n",
        "[snapshot]\nx = 1\n",
        "# nothing\n",
        "[[rule]]\nargv = ['a']\n",
        "[[rule]\n",
    ],
)
def test_a_patch_holds_only_rule_and_class_tables(patch):
    with pytest.raises(PatchError):
        merge_text(BASE, patch)


def test_a_dry_run_proves_the_change_and_changes_nothing(tmp_path, settings):
    patch = _write(tmp_path, "p.toml", WIDEN)
    before = (settings.config_dir / "profiles" / "mine.toml").read_text()
    report = apply_patch(
        patch,
        expect_allowed=["tool one gamma"],
        expect_refused=["tool one delta"],
        settings=settings,
    )
    assert report["ok"] and report["mode"] == "dry-run" and report["checked"] == 2
    assert (settings.config_dir / "profiles" / "mine.toml").read_text() == before
    assert not (settings.data_dir / "backups").exists()


def test_apply_writes_the_profile_and_keeps_a_backup(tmp_path, settings):
    patch = _write(tmp_path, "p.toml", WIDEN)
    before = (settings.config_dir / "profiles" / "mine.toml").read_text()
    report = apply_patch(
        patch, expect_allowed=["tool one gamma"], apply=True, settings=settings
    )
    assert report["ok"] and report["mode"] == "applied"
    assert "gamma" in (settings.config_dir / "profiles" / "mine.toml").read_text()
    assert Path(report["backup"]).read_text() == before


def test_a_wrong_answer_restores_the_profile_and_the_flag(tmp_path, settings):
    patch = _write(tmp_path, "p.toml", NEW_GATED)
    target = settings.config_dir / "profiles" / "mine.toml"
    before = target.read_text()
    report = apply_patch(
        patch,
        expect_allowed=["tool three"],
        expect_refused=["tool one alpha"],  # the patch does not refuse this: it must be undone
        flag="write",
        apply=True,
        settings=settings,
    )
    assert not report["ok"] and report["mode"] == "restored"
    assert report["wrong_refused"] and report["wrong_allowed"] == []
    assert target.read_text() == before
    assert not (settings.config_dir / "allow-write").exists()


def test_a_gated_class_is_allowed_only_with_its_flag(tmp_path, settings):
    patch = _write(tmp_path, "p.toml", NEW_GATED)
    without = apply_patch(patch, expect_allowed=["tool three"], settings=settings)
    assert not without["ok"] and "switched off" in without["wrong_allowed"][0]
    with_flag = apply_patch(
        patch, expect_allowed=["tool three"], flag="allow-write", settings=settings
    )
    assert with_flag["ok"] and with_flag["flag"] == "allow-write"
    assert not (settings.config_dir / "allow-write").exists()  # a dry run creates nothing
    done = apply_patch(
        patch, expect_allowed=["tool three"], flag="write", apply=True, settings=settings
    )
    assert done["ok"] and (settings.config_dir / "allow-write").exists()


def test_an_existing_flag_survives_a_restore(tmp_path, settings):
    (settings.config_dir / "allow-write").write_text("")
    patch = _write(tmp_path, "p.toml", NEW_GATED)
    report = apply_patch(
        patch, expect_refused=["tool three"], flag="write", apply=True, settings=settings
    )
    assert report["mode"] == "restored" and (settings.config_dir / "allow-write").exists()


def test_a_profile_that_is_not_private_yet_is_created_as_an_extension_and_removed_on_a_mismatch(
    tmp_path,
):
    cfg = tmp_path / "cfg"
    s = Settings(profile="claude-fleet", config_dir=cfg, data_dir=tmp_path / "data")
    patch = _write(
        tmp_path,
        "p.toml",
        '[[rule]]\nmatch = ["crowsnest", "roster"]\nargv = ["crowsnest", "roster"]\n',
    )
    target = cfg / "profiles" / "claude-fleet.toml"
    ok = apply_patch(
        patch,
        expect_allowed=["crowsnest roster"],
        expect_refused=["crowsnest roster --json"],
        apply=True,
        settings=s,
    )
    assert ok["ok"] and target.read_text().startswith('extends = "claude-fleet"')
    target.unlink()
    bad = apply_patch(
        patch,
        expect_allowed=["crowsnest triage"],
        expect_refused=["crowsnest triage"],
        apply=True,
        settings=s,
    )
    assert bad["mode"] == "restored" and not target.exists()


def test_requests_are_read_one_per_line(tmp_path):
    f = _write(tmp_path, "r.txt", "# why\n\ntool one alpha\n  tool two  \n")
    assert read_requests(f) == ["tool one alpha", "tool two"]


def test_the_command_line_dry_runs_by_default_and_exits_1_on_a_mismatch(
    tmp_path, settings, monkeypatch, capsys
):
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(settings.config_dir))
    monkeypatch.setenv("HATCHWAY_DATA_DIR", str(settings.data_dir))
    (settings.config_dir / "config.toml").write_text('profile = "mine"\n')
    patch = _write(tmp_path, "p.toml", WIDEN)
    good = _write(tmp_path, "good.txt", "tool one gamma\n")
    bad = _write(tmp_path, "bad.txt", "tool one alpha\n")
    assert main(["profile", "apply", str(patch), "--expect-allowed", str(good)]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "dry-run"
    assert main(["profile", "apply", str(patch), "--expect-refused", str(bad)]) == 1
    assert main(["profile", "apply", str(tmp_path / "missing.toml")]) == 2
    assert "gamma" not in (settings.config_dir / "profiles" / "mine.toml").read_text()
    assert (
        main(["profile", "apply", str(patch), "--expect-allowed", str(good), "--apply"]) == 0
    )
    assert "gamma" in (settings.config_dir / "profiles" / "mine.toml").read_text()
    assert os.access(settings.config_dir / "profiles" / "mine.toml", os.R_OK)


def test_a_sub_table_stays_with_its_rule():
    base = (
        BASE
        + '\n[[rule]]\nmatch = ["tool", "four"]\nargv = ["tool", "four"]\n\n[[rule.value_flags]]\nnames = ["--x"]\npattern = "a"\n'
    )
    patch = '[[rule]]\nmatch = ["tool", "one"]\nargv = ["tool", "one"]\n'
    new, _ = merge_text(base, patch)
    four = next(r for r in tomllib.loads(new)["rule"] if r["match"] == ["tool", "four"])
    assert four["value_flags"][0]["names"] == ["--x"]


_QUOTE_TRICK = "argv = ['tool', 'one']\nhelp = 'has \"\"\"'"


def test_a_triple_quote_inside_a_one_line_string_no_longer_fools_the_scanner(
    tmp_path, settings
):
    """It used to open a multi-line string for the scanner, which then missed every header after it."""
    target = settings.config_dir / "profiles" / "mine.toml"
    target.write_text(BASE.replace('argv = ["tool", "one"]', _QUOTE_TRICK, 1))
    patch = _write(tmp_path, "p.toml", WIDEN)
    apply_patch(patch, expect_allowed=["tool one gamma"], apply=True, settings=settings)
    text = target.read_text()  # tool one replaced whole; tool two (after the trick) intact
    assert "gamma" in text and "looks like a table" in text


def test_a_scanner_that_is_fooled_is_refused_not_applied(tmp_path, settings, monkeypatch):
    """The real merge is the safety net: a text merge that differs from it never lands."""
    import hatchway.apply as apply_mod

    def counting(line, inside=""):  # the old scan: an odd count of a triple quote toggles
        for quote in ('"' * 3, "'" * 3):
            if line.count(quote) % 2:
                inside = "" if inside == quote else (inside or quote)
        return inside

    monkeypatch.setattr(apply_mod, "_open_string_after", counting)
    target = settings.config_dir / "profiles" / "mine.toml"
    target.write_text(BASE.replace('argv = ["tool", "one"]', _QUOTE_TRICK, 1))
    before = target.read_text()
    patch = _write(tmp_path, "p.toml", WIDEN)
    with pytest.raises(PatchError):
        apply_patch(patch, expect_allowed=["tool one gamma"], apply=True, settings=settings)
    assert target.read_text() == before


def test_a_patch_cannot_drop_a_gate(tmp_path, settings):
    target = settings.config_dir / "profiles" / "mine.toml"
    target.write_text(BASE + '\n[classes.write]\nrequires_flag = "allow-write"\n')
    patch = _write(tmp_path, "p.toml", '[classes.write]\ndescription = "x"\n')
    with pytest.raises(PatchError):
        apply_patch(patch, expect_refused=["tool one delta"], settings=settings)


def test_a_patch_cannot_rename_a_gate(tmp_path, settings):
    target = settings.config_dir / "profiles" / "mine.toml"
    target.write_text(BASE + '\n[classes.write]\nrequires_flag = "allow-write"\n')
    patch = _write(tmp_path, "p.toml", '[classes.write]\nrequires_flag = "other"\n')
    with pytest.raises(PatchError, match=r"'other'.*'allow-write'"):
        apply_patch(patch, expect_refused=["tool one delta"], settings=settings)


def test_a_change_nobody_checks_is_not_applied(tmp_path, settings):
    with pytest.raises(PatchError, match="at least one"):
        apply_patch(_write(tmp_path, "p.toml", WIDEN), apply=True, settings=settings)


def test_a_profile_that_cannot_load_is_never_written(tmp_path, settings):
    target = settings.config_dir / "profiles" / "mine.toml"
    before = target.read_text()
    broken = _write(tmp_path, "p.toml", '[[rule]]\nmatch = ["tool", "bad"]\nkind = "exec"\n')
    with pytest.raises(ValueError):
        apply_patch(
            broken, expect_allowed=["tool bad"], flag="x", apply=True, settings=settings
        )
    assert target.read_text() == before and not (settings.config_dir / "allow-x").exists()


def test_a_fooled_scanner_that_drops_a_narrow_or_snapshot_table_is_refused(monkeypatch):
    """The rules and classes can come out right while a later table is lost: still refused."""
    import hatchway.apply as apply_mod

    def counting(line, inside=""):  # the old scan
        for quote in ('"' * 3, "'" * 3):
            if line.count(quote) % 2:
                inside = "" if inside == quote else (inside or quote)
        return inside

    monkeypatch.setattr(apply_mod, "_open_string_after", counting)
    current = (
        '[[rule]]\nmatch = ["tool", "one"]\n' + _QUOTE_TRICK.split("\n", 1)[1] + "\n"
        'argv = ["tool", "one"]\n\n'
        '[[snapshot]]\nname = "s"\nrequest = "tool one alpha"\n\n'
        '[[narrow]]\ntool = "one"\npositional_pattern = "alpha"\n'
    )
    patch = '[[rule]]\nmatch = ["tool", "one"]\nargv = ["tool", "one", "-q"]\n'
    merged, _ = apply_mod.merge_text(current, patch)
    with pytest.raises(PatchError, match=r"changes \['narrow', 'snapshot'\]"):
        apply_mod._check_against_the_real_merge(current, patch, merged)


def test_a_nan_in_an_untouched_table_does_not_refuse_every_patch(tmp_path):
    from hatchway.apply import _check_against_the_real_merge, merge_text

    current = (
        '[mcp]\nweight = nan\n\n[[rule]]\nmatch = ["tool", "one"]\nargv = ["tool", "one"]\n'
    )
    patch = '[[rule]]\nmatch = ["tool", "one"]\nargv = ["tool", "one", "-q"]\n'
    merged, _ = merge_text(current, patch)
    _check_against_the_real_merge(current, patch, merged)  # no PatchError
