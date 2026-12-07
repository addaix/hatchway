"""install_skills links the bundled skills through the vendored installer (hatchway/_bundled.py)."""

from hatchway import install_skills
from hatchway.install import SKILLS_DIR


def test_links_every_bundled_skill_then_is_idempotent(tmp_path):
    home = tmp_path / "home"
    rows = install_skills(homes=[home])
    names = sorted(p.name for p in SKILLS_DIR.iterdir() if p.is_dir())
    assert [r["name"] for r in rows if r["kind"] == "skill"] == names
    assert {r["action"] for r in rows} == {"install"}
    for name in names:
        assert (home / "skills" / name).resolve() == (SKILLS_DIR / name).resolve()
    assert {r["action"] for r in install_skills(homes=[home])} == {"ok"}


def test_something_else_is_a_conflict_unless_forced(tmp_path):
    home = tmp_path / "home"
    name = next(p.name for p in SKILLS_DIR.iterdir() if p.is_dir())
    (home / "skills" / name).mkdir(parents=True)
    assert {r["name"]: r["action"] for r in install_skills(homes=[home])}[name] == "conflict"
    assert {r["name"]: r["action"] for r in install_skills(homes=[home], force=True)}[
        name
    ] == "install"


def test_dry_run_places_nothing(tmp_path):
    install_skills(homes=[tmp_path / "home"], dry_run=True)
    assert not (tmp_path / "home").exists()
