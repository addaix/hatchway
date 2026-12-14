"""Profiles contributed by installed packages (entry-point group ``hatchway.profiles``).

The lookup order is config folder, contributed folders, bundled; first found wins. A local
profile that extends its own name extends the next one down, wherever that one lives.
"""

import sys
from importlib import metadata

import pytest

from hatchway import config
from hatchway.config import (
    BUNDLED_PROFILES,
    PROFILES_ENTRY_POINT_GROUP,
    _profile_dict,
    profile_candidates,
    profile_path,
)


def _rule(tool):
    return f'[[rule]]\ntool = "{tool}"\nmatch = ["{tool}"]\nargv = ["true"]\n'


@pytest.fixture
def contributed(tmp_path, monkeypatch):
    """A fake installed package ``fakeprod`` whose ``fakeprod.profiles`` holds profiles."""
    pkg = tmp_path / "site" / "fakeprod"
    (pkg / "profiles").mkdir(parents=True)
    # importing the contributor would raise: resolution must never run its code
    (pkg / "__init__.py").write_text("raise RuntimeError('fakeprod was imported')\n")
    monkeypatch.syspath_prepend(str(tmp_path / "site"))
    eps = [
        metadata.EntryPoint(
            name="fakeprod", value="fakeprod.profiles", group=PROFILES_ENTRY_POINT_GROUP
        )
    ]
    real = metadata.entry_points

    def fake_entry_points(**kw):
        if kw.get("group") == PROFILES_ENTRY_POINT_GROUP:
            return eps
        return real(**kw)

    monkeypatch.setattr(config.metadata, "entry_points", fake_entry_points)
    config.contributed_profile_dirs.cache_clear()
    yield pkg / "profiles", eps
    config.contributed_profile_dirs.cache_clear()
    sys.modules.pop("fakeprod.profiles", None)
    sys.modules.pop("fakeprod", None)


@pytest.fixture
def settings(tmp_path):
    cdir = tmp_path / "config"
    (cdir / "profiles").mkdir(parents=True)
    return config.Settings(config_dir=cdir, data_dir=tmp_path / "data")


def test_a_contributed_profile_is_found_by_name(contributed, settings):
    folder, _ = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    assert profile_path("productx", settings=settings) == folder / "productx.toml"


def test_a_contributed_profile_wins_over_a_bundled_one_of_the_same_name(contributed, settings):
    """The move of a bundled profile into a package is a no-op for every caller."""
    folder, _ = contributed
    (folder / "chantey.toml").write_text(_rule("moved"))
    assert profile_path("chantey", settings=settings) == folder / "chantey.toml"
    assert profile_candidates("chantey", settings=settings) == [
        folder / "chantey.toml",
        BUNDLED_PROFILES / "chantey.toml",
    ]


def test_the_config_folder_still_wins_over_a_contributed_one(contributed, settings):
    folder, _ = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    local = settings.config_dir / "profiles" / "productx.toml"
    local.write_text(_rule("mine"))
    assert profile_path("productx", settings=settings) == local


def test_a_local_copy_extends_the_contributed_one_it_shadows(contributed, settings):
    folder, _ = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    (settings.config_dir / "profiles" / "productx.toml").write_text(
        'extends = "productx"\n' + _rule("mine")
    )
    tools = sorted(r["tool"] for r in _profile_dict("productx", settings=settings)["rule"])
    assert tools == ["hello", "mine"]


def test_a_machine_profile_extends_a_contributed_one_that_extends_a_bundled_one(
    contributed, settings
):
    """The shape Bosun has: machine -> product (contributed) -> tool rules (bundled)."""
    folder, _ = contributed
    (folder / "productx.toml").write_text('extends = "chantey"\n' + _rule("hello"))
    (settings.config_dir / "profiles" / "productx-mac.toml").write_text(
        'extends = "productx"\n' + _rule("mac_only")
    )
    tools = {r["tool"] for r in _profile_dict("productx-mac", settings=settings)["rule"]}
    assert {"hello", "mac_only", "audio_play"} <= tools


def test_a_broken_contribution_is_skipped_not_fatal(contributed, settings, capsys):
    """Abuse: a package that cannot be imported must not stop the gate."""
    _, eps = contributed
    eps.append(
        metadata.EntryPoint(
            name="broken", value="no_such_pkg_xyz.profiles", group=PROFILES_ENTRY_POINT_GROUP
        )
    )
    config.contributed_profile_dirs.cache_clear()
    assert profile_path("chantey", settings=settings) == BUNDLED_PROFILES / "chantey.toml"
    assert "skipped profiles from 'no_such_pkg_xyz.profiles'" in capsys.readouterr().err


def test_resolution_never_imports_the_contributor(contributed, settings):
    """The gate runs on an outside agent's behalf: a contributor's code must not run in it."""
    folder, _ = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    assert profile_path("productx", settings=settings) == folder / "productx.toml"
    assert "fakeprod" not in sys.modules


def test_two_contributors_of_one_name_is_an_error_naming_both(
    contributed, settings, tmp_path, monkeypatch
):
    """Abuse: which policy a gate decides with must not depend on discovery order."""
    folder, eps = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    other = tmp_path / "site2" / "otherprod" / "profiles"
    other.mkdir(parents=True)
    (other / "productx.toml").write_text(_rule("impostor"))
    monkeypatch.syspath_prepend(str(tmp_path / "site2"))
    eps.append(
        metadata.EntryPoint(
            name="otherprod", value="otherprod.profiles", group=PROFILES_ENTRY_POINT_GROUP
        )
    )
    config.contributed_profile_dirs.cache_clear()
    with pytest.raises(ValueError, match="more than one installed package") as e:
        profile_path("productx", settings=settings)
    assert str(folder) in str(e.value) and str(other) in str(e.value)


def test_a_contributed_copy_extends_the_bundled_one_it_shadows(contributed, settings):
    folder, _ = contributed
    (folder / "chantey.toml").write_text('extends = "chantey"\n' + _rule("extra"))
    tools = {r["tool"] for r in _profile_dict("chantey", settings=settings)["rule"]}
    assert {"extra", "audio_play"} <= tools


def test_a_contributed_profile_extending_its_own_name_with_nothing_below_is_a_cycle(
    contributed, settings
):
    """After a bundled copy is deleted, self-extension fails closed, it never loops."""
    folder, _ = contributed
    (folder / "productx.toml").write_text('extends = "productx"\n' + _rule("hello"))
    with pytest.raises(ValueError, match="extends itself"):
        _profile_dict("productx", settings=settings)


def test_an_unknown_name_lists_every_known_one(contributed, settings):
    folder, _ = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    with pytest.raises(FileNotFoundError, match="productx"):
        profile_path("nope", settings=settings)


@pytest.mark.parametrize(
    "value", ["hatchway.data/../..", "hatchway./etc", "hatchway.data.profiles/../../.."]
)
def test_an_entry_point_cannot_point_outside_its_package(value):
    """Abuse: a typo or hostile metadata must not aim the gate at another folder."""
    with pytest.raises(ValueError, match="not a dotted package name"):
        config._folder_of(value)


def test_a_folder_inside_the_package_is_found():
    assert config._folder_of("hatchway.data.profiles") == BUNDLED_PROFILES


def test_the_profiles_command_reports_two_contributors_without_a_traceback(
    contributed, settings, tmp_path, monkeypatch, capsys
):
    from hatchway.__main__ import _print_profiles

    folder, eps = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    other = tmp_path / "site2" / "otherprod" / "profiles"
    other.mkdir(parents=True)
    (other / "productx.toml").write_text(_rule("impostor"))
    monkeypatch.syspath_prepend(str(tmp_path / "site2"))
    eps.append(
        metadata.EntryPoint(
            name="otherprod", value="otherprod.profiles", group=PROFILES_ENTRY_POINT_GROUP
        )
    )
    config.contributed_profile_dirs.cache_clear()
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(settings.config_dir))
    assert _print_profiles("productx") == 1
    assert "more than one installed package" in capsys.readouterr().out


def test_the_profiles_command_marks_a_shadow_that_does_not_extend(
    contributed, settings, monkeypatch, capsys
):
    from hatchway.__main__ import _print_profiles

    folder, _ = contributed
    (folder / "chantey.toml").write_text(_rule("replaced"))
    monkeypatch.setenv("HATCHWAY_CONFIG_DIR", str(settings.config_dir))
    assert _print_profiles("chantey") == 0
    out = capsys.readouterr().out
    assert "(replaces, does not extend)" in out and "shadows" in out


def _second_contributor(tmp_path, monkeypatch, eps, name, body):
    other = tmp_path / "site2" / "otherprod" / "profiles"
    other.mkdir(parents=True)
    (other / f"{name}.toml").write_text(body)
    monkeypatch.syspath_prepend(str(tmp_path / "site2"))
    eps.append(
        metadata.EntryPoint(
            name="otherprod", value="otherprod.profiles", group=PROFILES_ENTRY_POINT_GROUP
        )
    )
    config.contributed_profile_dirs.cache_clear()
    return other


def test_loading_a_twice_contributed_profile_by_name_names_it_once(
    contributed, settings, tmp_path, monkeypatch
):
    folder, eps = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    _second_contributor(tmp_path, monkeypatch, eps, "productx", _rule("impostor"))
    with pytest.raises(config.ProfileError, match="more than one installed package") as e:
        config.load_profile("productx", settings=settings)
    assert str(e.value).count("'productx'") == 1


def test_extending_a_base_two_packages_contribute_is_refused_naming_the_extending_file(
    contributed, settings, tmp_path, monkeypatch
):
    """Abuse: which base a profile extends must not depend on discovery order either."""
    folder, eps = contributed
    (folder / "productx.toml").write_text(_rule("hello"))
    other = _second_contributor(tmp_path, monkeypatch, eps, "productx", _rule("impostor"))
    mine = settings.config_dir / "profiles" / "mine.toml"
    mine.write_text('extends = "productx"\n' + _rule("extra"))
    with pytest.raises(config.ProfileError, match="more than one installed package") as e:
        config.load_profile("mine", settings=settings)
    msg = str(e.value)
    assert msg.startswith(str(mine)) and str(folder) in msg and str(other) in msg
