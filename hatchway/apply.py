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
import json
import re
import shutil
import tempfile
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path

from hatchway.config import Settings, _merge_profiles, load_profile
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
        if header and re.match(r"rule[.\s]", header.group(1).strip()) and sections:
            header = None  # [[rule.value_flags]] belongs to the rule before it
        if header:
            double = line.lstrip().startswith("[[")
            sections.append((("[[" if double else "[") + header.group(1).strip(), [line]))
        elif sections:
            sections[-1][1].append(line)
        else:
            preamble.append(line)
        inside = _open_string_after(line, inside)
    return "".join(preamble), [(name, "".join(lines)) for name, lines in sections]


_TRIPLES = ('"""', "'''")


def _open_string_after(line: str, inside: str = "") -> str:
    r"""The multi-line string (a triple quote) still open at the end of ``line``, or ``""``.

    A real scan, not a count: a quote inside another string or a comment opens nothing.

    >>> q = '"' * 3
    >>> _open_string_after("x = '" + q + "'"), _open_string_after("x = 1  # " + q)
    ('', '')
    >>> _open_string_after("help = " + q + "first line") == q
    True
    >>> _open_string_after("last line" + q, q), _open_string_after("a \\" + q + " b", q) == q
    ('', True)
    """
    i, n = 0, len(line)
    while i < n:
        if inside:
            if inside == _TRIPLES[0] and line[i] == "\\":
                i += 2  # an escaped character never closes a basic string
            elif line.startswith(inside, i):
                inside, i = "", i + 3
            else:
                i += 1
            continue
        c = line[i]
        if c == "#":
            break  # a comment runs to the end of the line
        if line.startswith(_TRIPLES, i):
            inside, i = line[i : i + 3], i + 3
        elif c in "\"'":  # a one-line string: skip past its closing quote
            j = i + 1
            while j < n and line[j] != c:
                j += 2 if c == '"' and line[j] == "\\" else 1
            i = j + 1
        else:
            i += 1
    return inside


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
        raise PatchError(
            "a patch holds only [[rule]] and [classes.NAME] tables, nothing before the first"
        )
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
            raise PatchError(
                f"a patch holds only [[rule]] and [classes.NAME] tables, not {name!r}"
            )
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


def _canonical(profile: dict) -> dict:
    """A parsed profile with its rules in a canonical order, to compare two of them."""
    rules = sorted(json.dumps(r, sort_keys=True) for r in profile.get("rule", ()))
    return {"rule": rules, "classes": profile.get("classes") or {}}


def _check_against_the_real_merge(current: str, patch: str, merged_text: str) -> None:
    """The text merge must equal ``config._merge_profiles`` and never remove a gate.

    The text merge keeps comments and layout; the real merge is what ``extends`` does. A
    patch whose text merge differs (a header inside a string fooled the scanner, a class
    table lost a key) is refused before anything is written.
    """
    base, patch_d, got = (tomllib.loads(t) for t in (current, patch, merged_text))
    patch_d = {k: v for k, v in patch_d.items() if k in ("rule", "classes")}
    try:
        want = _merge_profiles(base, patch_d)
    except ValueError as e:  # e.g. the patch renames a gate: what `extends` refuses
        raise PatchError(str(e)) from e
    if _canonical(want) != _canonical(got):
        raise PatchError(
            "the merged text does not equal what `extends` would produce (a class table "
            "that drops a key of the one it replaces, or TOML the scanner cannot split "
            "safely); restate the whole class table in the patch"
        )
    # A patch carries rules and classes only: anything else ([[narrow]], [[snapshot]],
    # extends, drop...) must come out as it went in, or the scanner lost a table
    untouched = (set(base) | set(got)) - {"rule", "classes"}

    def same(a: object, b: object) -> bool:  # by text: a `nan` is never equal to itself
        return json.dumps(a, sort_keys=True, default=str) == json.dumps(
            b, sort_keys=True, default=str
        )

    if changed := sorted(k for k in untouched if not same(base.get(k), got.get(k))):
        raise PatchError(
            f"the merged text changes {changed}, which a patch never touches (TOML the "
            "scanner cannot split safely); nothing was written"
        )
    for name, table in (base.get("classes") or {}).items():
        gate = table.get("requires_flag")
        if gate and (got.get("classes", {}).get(name, {}) or {}).get("requires_flag") != gate:
            raise PatchError(f"the patch would remove the gate of class {name!r}")


def _ensure_blank(bodies: Iterable[str]) -> list[str]:
    return [b if b.endswith("\n") else b + "\n" for b in bodies]


def read_requests(path: str | Path) -> list[str]:
    """One request per line of ``path``; blank lines and lines starting with ``#`` are skipped."""
    lines = Path(path).expanduser().read_text(encoding="utf-8").splitlines()
    return [x.strip() for x in lines if x.strip() and not x.lstrip().startswith("#")]


def _verdicts(
    requests: Sequence[str],
    want_allowed: bool,
    *,
    profile: str,
    settings: Settings,
    flags: frozenset,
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
            trees=settings.served_trees(),
        )
        if decision.allowed != want_allowed:
            wrong.append(
                f"{request}  ({'refused: ' + decision.reason if not decision.allowed else 'allowed'})"
            )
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
    _check_against_the_real_merge(base, patch_text, new_text)
    if not (expect_allowed or expect_refused):
        raise PatchError(
            "give at least one --expect-allowed or --expect-refused request: a change nobody checks is not applied"
        )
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

    # prove it in a scratch copy first: the live gate never serves a profile that failed
    dry = apply_patch(
        patch,
        expect_allowed=expect_allowed,
        expect_refused=expect_refused,
        flag=flag,
        profile=profile,
        apply=False,
        settings=settings,
    )
    if not dry["ok"]:
        return {**dry, "mode": "restored"}  # nothing was written: "restored" = left as it was
    saved = backup(target, settings=settings) if existing is not None else None
    report["backup"] = str(saved) if saved else None
    try:
        _write_private(target, new_text)
        if flag_file and not flag_exists:
            _write_private(flag_file, "")
        check(settings, settings.flags_present())
    except BaseException:
        report["ok"] = False
        raise
    finally:
        if not report["ok"]:
            if existing is None:
                target.unlink(missing_ok=True)
            else:
                _write_private(target, existing)
            if flag_file and not flag_exists:
                flag_file.unlink(missing_ok=True)
            report["mode"] = "restored"
    report["mode"] = "applied" if report["ok"] else "restored"
    return report
