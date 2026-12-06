"""Change a machine's private profile and prove the change, or put it back.

``hatchway profile apply PATCH.toml --expect-allowed FILE --expect-refused FILE`` does what
the owner's two one-off scripts did, once: read the machine's private profile, replace the
rules the patch names (by ``match``, exactly as ``extends`` merges them), create a flag file
if asked, then decide every expected request and compare. It is a dry run unless told to
apply: the dry run builds the result in a scratch copy of the config folder, so nothing real
changes. An apply backs the profile up first and restores it (and removes a flag it created)
when any expectation fails, then says which.

``--flag NAME`` creates the flag file ``allow-NAME`` (a gated class's ``requires_flag``) when applying.

A patch is a profile fragment: ``[[rule]]`` tables, and ``[classes.NAME]`` tables, nothing
else. Its text is kept as written, so a reviewer reads the file that is applied.
"""

from __future__ import annotations

import dataclasses
import re
import shutil
import tempfile
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path

from hatchway.config import Settings, load_profile
from hatchway.install import _write_private, backup
from hatchway.policy import decide

__all__ = ["PatchError", "apply_patch", "merge_text", "read_requests"]

_HEADER = re.compile(r"^\s*\[\[?\s*([A-Za-z0-9_.\-\"' ]+?)\s*\]\]?\s*(#.*)?$")


class PatchError(ValueError):
    """The patch or the profile it is applied to is not something this command can merge."""


def _sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """``(preamble, [(table name, text of the table)])``: a table runs to the next table header.

    A line inside a multi-line string is never a header: the scan tracks ``\"\"\"`` and
    ``'''`` across lines.
    """
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    inside = ""
    for line in text.splitlines(keepends=True):
        header = None if inside else _HEADER.match(line)
        if header:
            double = line.lstrip().startswith("[[")
            sections.append((("[[" if double else "[") + header.group(1).strip(), [line]))
        elif sections:
            sections[-1][1].append(line)
        else:
            preamble.append(line)
        for quote in ('"""', "'''"):
            if line.count(quote) % 2:
                inside = "" if inside == quote else (inside or quote)
    return "".join(preamble), [(name, "".join(lines)) for name, lines in sections]


def _match_of(table_text: str) -> tuple[str, ...]:
    """The ``match`` of one ``[[rule]]`` table."""
    try:
        parsed = tomllib.loads(table_text)
        return tuple(parsed["rule"][0]["match"])
    except (tomllib.TOMLDecodeError, KeyError, IndexError, TypeError) as error:
        raise PatchError(f"a [[rule]] table has no readable match: {error}") from None


def merge_text(current: str, patch: str) -> tuple[str, dict]:
    """``current`` with the patch's tables in: a rule replaces the rule with the same ``match``, a class table the same class table.

    Returns the new text and ``{"replaced": [...], "added": [...]}`` (rule matches and
    class names). Everything else in ``current`` is kept as written.

    >>> new, report = merge_text(
    ...     '[[rule]]\\nmatch = ["a"]\\nargv = ["a"]\\n',
    ...     '[[rule]]\\nmatch = ["a"]\\nargv = ["a", "-q"]\\n',
    ... )
    >>> report, new.count("[[rule]]"), '"-q"' in new
    ({'replaced': ['a'], 'added': []}, 1, True)
    """
    pre, patch_sections = _sections(patch)
    if pre.strip() and not all(
        line.strip().startswith("#") or not line.strip() for line in pre.splitlines()
    ):
        raise PatchError("a patch holds only [[rule]] and [classes.NAME] tables, nothing before the first")
    try:
        tomllib.loads(patch)
    except tomllib.TOMLDecodeError as error:
        raise PatchError(f"the patch is not valid TOML: {error}") from None
    keys: list[tuple[str, tuple]] = []
    for name, body in patch_sections:
        if name == "[[rule":
            keys.append(("rule", _match_of(body)))
        elif name.startswith("[classes."):
            keys.append(("class", (name,)))
        else:
            raise PatchError(f"a patch holds only [[rule]] and [classes.NAME] tables, not {name!r}")
    if not keys:
        raise PatchError("the patch holds no [[rule]] or [classes.NAME] table")
    wanted = set(keys)
    kept, replaced = [], []
    head, sections = _sections(current)
    for name, body in sections:
        key = ("rule", _match_of(body)) if name == "[[rule" else ("class", (name,))
        if key in wanted:
            replaced.append(key)
        else:
            kept.append(body)
    out = head + "".join(_ensure_blank(kept))
    for _, body in patch_sections:
        out = (out.rstrip("\n") + "\n\n" if out.strip() else "") + body.rstrip("\n") + "\n"
    label = lambda key: " ".join(key[1]) if key[0] == "rule" else key[1][0][1:]
    report = {
        "replaced": [label(k) for k in keys if k in replaced],
        "added": [label(k) for k in keys if k not in replaced],
    }
    return out, report


def _ensure_blank(bodies: Iterable[str]) -> list[str]:
    return [b if b.endswith("\n") else b + "\n" for b in bodies]


def read_requests(path: str | Path) -> list[str]:
    """One request per line of ``path``; blank lines and lines starting with ``#`` are skipped."""
    lines = Path(path).expanduser().read_text(encoding="utf-8").splitlines()
    return [x.strip() for x in lines if x.strip() and not x.lstrip().startswith("#")]


def _verdicts(
    requests: Sequence[str], want_allowed: bool, *, profile: str, settings: Settings, flags: frozenset
) -> list[str]:
    """The requests whose decision is not the wanted one."""
    loaded = load_profile(profile, settings=settings)
    wrong = []
    for request in requests:
        decision = decide(
            request,
            loaded,
            flags_present=flags,
            dispatch_roots=settings.dispatch_roots,
            roots=settings.all_roots(),
        )
        if decision.allowed != want_allowed:
            wrong.append(f"{request}  ({'refused: ' + decision.reason if not decision.allowed else 'allowed'})")
    return wrong


def apply_patch(
    patch: str | Path,
    *,
    expect_allowed: Sequence[str] = (),
    expect_refused: Sequence[str] = (),
    flag: str | None = None,
    profile: str | None = None,
    apply: bool = False,
    settings: Settings,
) -> dict:
    """Merge ``patch`` into the private profile ``profile`` (default: the configured one) and check the expectations.

    Without ``apply`` the result is computed in a scratch copy of the config folder and
    nothing real changes. With it, the profile is backed up, written, checked as the gate
    will see it, and restored (a flag this call created removed too) when any expectation
    fails. ``mode`` in the result is ``dry-run``, ``applied`` or ``restored``; ``ok`` says
    whether every expectation held.
    """
    name = profile or settings.profile
    if not re.fullmatch(r"[\w.-]+", name):
        raise PatchError(f"{name!r} is not a profile name")
    if flag is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", flag) or flag == "allow-":
        raise PatchError(f"{flag!r} is not a flag name")
    patch_text = Path(patch).expanduser().read_text(encoding="utf-8")
    target = settings.config_dir / "profiles" / f"{name}.toml"
    existing = target.read_text(encoding="utf-8") if target.is_file() else None
    # a private profile of a name that is not yet private extends the profile it shadows
    base = existing if existing is not None else f'extends = "{name}"\n\n'
    new_text, merged = merge_text(base, patch_text)
    try:
        tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as error:
        raise PatchError(f"the merged profile is not valid TOML: {error}") from None
    flag = None if flag is None else (flag if flag.startswith("allow-") else f"allow-{flag}")
    flag_file = settings.config_dir / flag if flag else None
    flag_exists = bool(flag_file and flag_file.exists())
    report: dict = {
        "profile": name,
        "path": str(target),
        "mode": "dry-run",
        "rules": merged,
        "flag": flag,
        "ok": False,
    }

    def check(on: Settings, flags: frozenset[str]) -> None:
        report["wrong_allowed"] = _verdicts(
            expect_allowed, True, profile=name, settings=on, flags=flags
        )
        report["wrong_refused"] = _verdicts(
            expect_refused, False, profile=name, settings=on, flags=flags
        )
        report["checked"] = len(expect_allowed) + len(expect_refused)
        report["ok"] = not (report["wrong_allowed"] or report["wrong_refused"])

    if not apply:
        with tempfile.TemporaryDirectory(prefix="hatchway-apply-") as scratch:
            copy = Path(scratch) / "config"
            if settings.config_dir.is_dir():
                shutil.copytree(settings.config_dir, copy)
            (copy / "profiles").mkdir(parents=True, exist_ok=True)
            (copy / "profiles" / f"{name}.toml").write_text(new_text, encoding="utf-8")
            trial = dataclasses.replace(settings, config_dir=copy)
            check(trial, trial.flags_present() | ({flag} if flag else set()))
        return report

    saved = backup(target, settings=settings) if existing is not None else None
    report["backup"] = str(saved) if saved else None
    _write_private(target, new_text)
    if flag_file and not flag_exists:
        _write_private(flag_file, "")
    check(settings, settings.flags_present())
    if report["ok"]:
        report["mode"] = "applied"
        return report
    if existing is None:
        target.unlink()
    else:
        _write_private(target, existing)
    if flag_file and not flag_exists and flag_file.exists():
        flag_file.unlink()
    report["mode"] = "restored"
    return report
