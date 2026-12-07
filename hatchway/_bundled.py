"""Vendored from ``skill/bundled.py`` (addaix/skill, with ``only=``, richer rows and
``install_counts``, skill 0.1.32): hatchway has no runtime dependencies on purpose, and that file
is written to be copied. Re-copy it, do not edit it here.

Link a package's bundled skills and agents into one or more Claude homes.

Packages that ship ``<pkg>/data/skills/<name>/`` (and ``<pkg>/data/agents/<name>.md``)
all need the same ~25 lines: link each into ``~/.claude/skills`` (or several Claude
homes, e.g. a second account's ``CLAUDE_CONFIG_DIR``), idempotently, reporting ``ok`` /
``install`` / ``conflict`` per asset and never overwriting something that is not ours
without ``force``. This is that mechanism, once.

**Pure standard library and self-contained on purpose**: a package that keeps zero
runtime dependencies can copy this file instead of depending on ``skill``.

>>> import tempfile, pathlib
>>> root = pathlib.Path(tempfile.mkdtemp())
>>> (root / "data/skills/demo").mkdir(parents=True)
>>> _ = (root / "data/skills/demo/SKILL.md").write_text("---\\nname: demo\\n---\\n")
>>> home = root / "home"
>>> [r["action"] for r in install_bundled(root / "data", homes=[home])]
['install']
>>> [r["action"] for r in install_bundled(root / "data", homes=[home])]
['ok']
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable, Sequence
from pathlib import Path

__all__ = ["claude_homes", "install_bundled", "install_counts"]

SKILLS_SUBDIR = "skills"
AGENTS_SUBDIR = "agents"


def claude_homes() -> list[Path]:
    """Every Claude Code home on this machine: ``~/.claude`` and ``~/.claude-*``.

    ``~/.claude`` counts whenever it exists (a fresh home has no ``skills`` folder yet,
    addaix/skill#37); another ``~/.claude-*`` folder counts when it has a ``skills``
    folder. ``CLAUDE_CONFIG_DIR``, when set, is included even if it has none yet.

    >>> all(isinstance(h, Path) for h in claude_homes())
    True
    """
    main = Path("~/.claude").expanduser()
    homes = [main] if main.is_dir() else []
    homes += [
        h for h in sorted(Path.home().glob(".claude-*")) if (h / SKILLS_SUBDIR).is_dir()
    ]
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    if configured and Path(configured).expanduser() not in homes:
        homes.append(Path(configured).expanduser())
    return homes


def _assets(source_dir: Path) -> list[tuple[Path, str]]:
    """``(source, path relative to a home)`` for every bundled skill dir and agent file."""
    skills, agents = source_dir / SKILLS_SUBDIR, source_dir / AGENTS_SUBDIR
    found = [
        (p, f"{SKILLS_SUBDIR}/{p.name}")
        for p in sorted(skills.iterdir() if skills.is_dir() else ())
        if p.is_dir()
    ]
    found += [(p, f"{AGENTS_SUBDIR}/{p.name}") for p in sorted(agents.glob("*.md"))]
    return found


def _asset_name(src: Path) -> str:
    return src.stem if src.is_file() else src.name


def _is_ours(dest: Path, src: Path) -> bool:
    """``dest`` already is a link to ``src`` (or a faithful copy of it)."""
    if dest.is_symlink():
        return (
            dest.resolve() == src.resolve()
        )  # (os.readlink can carry a \\?\ prefix on Windows)
    if dest.is_file() and src.is_file():
        return dest.read_bytes() == src.read_bytes()
    if dest.is_dir() and src.is_dir() and not dest.is_symlink():
        return _tree(dest) == _tree(src)
    return False


def _tree(root: Path) -> dict[str, bytes]:
    """``{relative path: bytes}`` of every file under ``root``."""
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _is_dangling(dest: Path) -> bool:
    """``dest`` is a link whose target is gone (say, a removed virtual environment's
    package data): it holds nothing, so replacing it loses nothing."""
    try:
        return dest.is_symlink() and not dest.exists()
    except OSError:  # unreadable: not known to be dangling
        return False


def _remove(dest: Path) -> None:
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    else:
        shutil.rmtree(dest)


def _place(src: Path, dest: Path) -> str:
    """Link ``src`` at ``dest``; copy where symlinks are unavailable. Returns the method."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(src, dest, target_is_directory=src.is_dir())
        return "symlink"
    except (OSError, NotImplementedError):
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
        return "copy"


def install_bundled(
    source_dir: str | Path,
    *,
    homes: Iterable[str | Path] | None = None,
    force: bool = False,
    dry_run: bool = False,
    only: Sequence[str] | None = None,
) -> list[dict]:
    """Install a package's bundled skills and agents into each Claude home.

    ``source_dir`` holds ``skills/<name>/`` directories and/or ``agents/<name>.md`` files
    (a package's ``data`` folder). ``homes`` defaults to :func:`claude_homes`. ``only``
    names the assets to install (default: all); an unknown name raises ``ValueError``.
    Returns one row per (home, asset) with these keys:

    - ``home``, ``name``: where and which asset;
    - ``kind``: ``"skill"`` or ``"agent"``;
    - ``destination``: the path it is (or would be) installed to;
    - ``action``: one of

      - ``"ok"``: already installed (a link to the source, or an identical copy);
      - ``"install"``: installed now (or would be, under ``dry_run``);
      - ``"conflict"``: something else is at that name; left alone unless ``force``.
        A dangling link at that name (its target gone) is not a conflict: it is replaced.

    - ``method``: ``"symlink"`` or ``"copy"``; empty when nothing was placed (``ok``,
      ``conflict``, ``dry_run``);
    - ``reason``: a short phrase: ``not present``, ``already linked``, ``replacing``
      (something was there and is replaced), ``identical copy`` or ``something else there``.

    ``source_dir`` may be relative: it is resolved first, so links point at the real
    source whatever the current directory is later.

    >>> install_bundled("/no/such/folder", homes=["/tmp/never-used"])
    []
    """
    source_dir = Path(source_dir).expanduser().resolve()
    homes = [
        Path(h).expanduser() for h in (homes if homes is not None else claude_homes())
    ]
    assets = [(src, rel, _asset_name(src)) for src, rel in _assets(source_dir)]
    if only is not None:
        wanted = [only] if isinstance(only, str) else list(only)
        known = {name for _, _, name in assets}
        unknown = [n for n in wanted if n not in known]
        if unknown:
            raise ValueError(
                f"no bundled asset named {', '.join(map(repr, unknown))}; "
                f"available: {sorted(known)}"
            )
        assets = [a for a in assets if a[2] in set(wanted)]
    rows: list[dict] = []
    for home in homes:
        for src, rel, name in assets:
            dest = home / rel
            exists = dest.exists() or dest.is_symlink()
            if _is_ours(dest, src):
                action = "ok"
                reason = "already linked" if dest.is_symlink() else "identical copy"
            else:
                replaceable = force or _is_dangling(dest)
                if exists and not replaceable:
                    action, reason = "conflict", "something else there"
                else:
                    action = "install"
                    reason = "replacing" if exists else "not present"
            row = {
                "home": str(home),
                "name": name,
                "kind": "skill" if src.is_dir() else "agent",
                "action": action,
                "destination": str(dest),
                "method": "",
                "reason": reason,
            }
            if action == "install" and not dry_run:
                if exists:
                    _remove(dest)
                row["method"] = _place(src, dest)
            rows.append(row)
    return rows


def install_counts(rows: Iterable[dict]) -> dict[str, int]:
    """Totals of :func:`install_bundled` rows by action, always with all three keys.

    >>> install_counts([{"action": "ok"}, {"action": "install"}, {"action": "ok"}])
    {'install': 1, 'ok': 2, 'conflict': 0}
    """
    counts = {"install": 0, "ok": 0, "conflict": 0}
    for row in rows:
        counts[row["action"]] = counts.get(row["action"], 0) + 1
    return counts
