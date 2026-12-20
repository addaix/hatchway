"""The allowlist decides correctly, and refuses everything an attacker would try."""

import pytest

from hatchway import decide, load_profile
from hatchway.policy import Profile

P = load_profile("claude-fleet")


def ok(req, **kw):
    d = decide(req, P, **kw)
    assert d.allowed, d.reason
    return d


def no(req, **kw):
    d = decide(req, P, **kw)
    assert not d.allowed, d.argv
    return d


def test_bare_and_flags():
    assert ok("crowsnest").argv == ("crowsnest", "roster", "--all-homes")
    assert ok("crowsnest --brief").argv[-1] == "--brief"
    assert ok("crowsnest triage -q --json").argv == (
        "crowsnest",
        "triage",
        "--all-homes",
        "-q",
        "--json",
    )


def test_positional_goes_after_double_dash():
    assert ok("crowsnest show muse-integrate").argv[-2:] == ("--", "muse-integrate")
    assert ok("crowsnest turns x --last=5").argv == (
        "crowsnest",
        "turns",
        "--all-homes",
        "--last",
        "5",
        "--",
        "x",
    )


def test_ol_never_verifies():
    assert "--no-verify" in ok("ol owed").argv
    assert ok("ol blocked -l 10").argv == ("ol", "blocked", "-l", "10")


@pytest.mark.parametrize(
    "req",
    [
        "",
        "bash",
        "sh -c id",
        "cat ~/.ssh/id_ed25519",
        "crowsnest; id",
        "crowsnest && id",
        "crowsnest | sh",
        "crowsnest $(id)",
        "crowsnest `id`",
        "crowsnest triage > /tmp/x",
        "crowsnest --home /etc",
        "crowsnest triage --all-homes --home=/",
        "crowsnest reap",
        "crowsnest kill x",
        "crowsnest lineage --backfill",
        "crowsnest report --out /tmp/x",
        "crowsnest show ../../etc/passwd",
        "crowsnest show -",
        "crowsnest show a b",
        "crowsnest show",
        "crowsnest turns x --last 99999",
        "ol dashboard --out /tmp/x",
        "ol owed --owners evil",
        "ol blocked --repos evil/x",
        "crowsnest intent send x hi",
        "rsync --server . /",
        "scp -t /tmp",
        "git-upload-pack x",
        "crowsnest triage\nid",
        "crowsnest 'a;b'",
    ],
)
def test_refused(req):
    no(req)


def test_snapshot_files_stay_inside(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "triage.md").write_text("hi")
    (tmp_path / "secret").write_text("no")
    (out / ".hidden").write_text("no")
    (out / "link").symlink_to(tmp_path / "secret")
    roots = {"out": str(out)}
    assert ok("snapshot triage.md", roots=roots).path == str(out / "triage.md")
    assert ok("snapshot", roots=roots).reason == "list"
    for bad in (
        "snapshot ../secret",
        "snapshot .hidden",
        "snapshot link",
        "snapshot /etc/passwd",
        "snapshot nope.md",
    ):
        no(bad, roots=roots)


def test_dispatch_is_gated(tmp_path):
    req = f"crowsnest spawn fix-ci --cwd {tmp_path} --prompt 'fix the CI; then stop'"
    assert "switched off" in no(req).reason
    flags = frozenset({"allow-dispatch"})
    assert "no dispatch roots" in no(req, flags_present=flags).reason
    d = ok(req, flags_present=flags, dispatch_roots=[str(tmp_path)])
    assert d.argv[:4] == ("crowsnest", "spawn", "--model", "sonnet")
    assert d.argv[-2:] == ("--", "fix-ci")
    outside = f"crowsnest spawn x1 --cwd {tmp_path.parent} --prompt hi"
    no(outside, flags_present=flags, dispatch_roots=[str(tmp_path)])
    no(
        f"crowsnest spawn x1 --cwd {tmp_path} --model opus",
        flags_present=flags,
        dispatch_roots=[str(tmp_path)],
    )
    for prompt in ("'--settings={\"permissions\": 1}'", "'-p x'", "' --add-dir=/'"):
        no(
            f"crowsnest spawn x1 --cwd {tmp_path} --prompt {prompt}",
            flags_present=flags,
            dispatch_roots=[str(tmp_path)],
        )
        no(
            f"crowsnest spawn x1 --cwd {tmp_path} --prompt={prompt}",
            flags_present=flags,
            dispatch_roots=[str(tmp_path)],
        )
    assert (
        "--permission-mode" in d.argv
        and d.argv[d.argv.index("--permission-mode") + 1] == "default"
    )
    no(
        f"crowsnest spawn x1 --cwd {tmp_path} --permission-mode bypassPermissions",
        flags_present=flags,
        dispatch_roots=[str(tmp_path)],
    )


_STDIN = Profile.from_dict(
    {
        "rule": [
            {
                "match": ["note"],
                "argv": ["annals", "publish", "-"],
                "value_flags": [
                    {"names": ["--title"], "free": True},
                    {"names": ["--text"], "free": True},
                ],
                "stdin": "--text",
            }
        ]
    }
)


def test_stdin_use():
    d = decide("note --title T --text '- a list; $HOME `x`'", _STDIN)
    assert d.allowed and d.stdin == "- a list; $HOME `x`"
    assert d.argv == ("annals", "publish", "-", "--title", "T")


def test_stdin_abuse():
    assert not decide("note --title T", _STDIN).allowed  # the body is required
    assert not decide("note --text 'a\x00b'", _STDIN).allowed  # NUL byte
    assert not decide("note --title -x --text t", _STDIN).allowed  # a non-stdin free value
    with pytest.raises(ValueError, match="free value flag"):
        Profile.from_dict(
            {
                "rule": [
                    {
                        "match": ["n"],
                        "argv": ["x"],
                        "stdin": "--text",
                        "value_flags": [{"names": ["--text"]}],
                    }
                ]
            }
        )


def test_a_refused_name_says_the_expected_form():
    """A refused positional names the form the rule expects, so a client can correct it."""
    rule = {
        "match": ["correspond", "send", "issue"],
        "class": "issue_write",
        "argv": ["correspond", "send", "--require-check"],
        "min_positional": 1,
        "max_positional": 1,
        "positional_pattern": "github:octo/app",
        "arg": "github:OWNER/REPO",
    }
    profile = Profile.from_dict({"rule": [rule], "classes": {"issue_write": {}}})
    d = decide("correspond send issue help", profile, flags_present=frozenset({"issue_write"}))
    assert not d.allowed
    assert "expected github:OWNER/REPO" in d.reason
    d = decide(
        "correspond send issue github:octo/app",
        profile,
        flags_present=frozenset({"issue_write"}),
    )
    assert d.allowed, d.reason
    assert d.argv[:3] == ("correspond", "send", "--require-check")


import re
import shlex


def _reject_profile():
    from hatchway.policy import Profile

    return Profile.from_dict(
        {
            "rule": [
                {
                    "match": ["annals", "publish"],
                    "argv": ["annals", "publish", "-"],
                    "value_flags": [
                        {"names": ["--title"], "free": True},
                        {
                            "names": ["--text"],
                            "free": True,
                            "reject": [
                                {
                                    "pattern": r"(?im)^paste this",
                                    "reason": "send only the text",
                                }
                            ],
                        },
                    ],
                    "stdin": "--text",
                }
            ]
        }
    )


def test_reject_refuses_a_value_it_finds_with_its_reason():
    from hatchway.policy import decide

    d = decide(
        shlex.join(["annals", "publish", "--text", "Paste this into a chat:\nhi"]),
        _reject_profile(),
    )
    assert not d.allowed and "send only the text" in d.reason


def test_reject_lets_other_values_through_and_spares_other_flags():
    from hatchway.policy import decide

    p = _reject_profile()
    ok = decide(
        shlex.join(
            ["annals", "publish", "--title", "Paste this (into a chat)", "--text", "hi"]
        ),
        p,
    )
    assert ok.allowed and ok.stdin == "hi"


def test_reject_entry_without_reason_or_with_bad_regex_fails_at_load():
    import pytest

    from hatchway.policy import ValueFlag

    with pytest.raises(ValueError, match="pattern and a reason"):
        ValueFlag.from_dict({"names": ["--text"], "reject": [{"pattern": "x"}]})
    with pytest.raises(ValueError, match="does not compile"):
        ValueFlag.from_dict({"names": ["--text"], "reject": [{"pattern": "(", "reason": "r"}]})


@pytest.mark.parametrize(
    "req",
    [
        "crowsnest turns x -l 1 --last 2",  # a flag and its alias count as the same flag
        "crowsnest turns x --last=1 -l 2",
        "crowsnest turns x --last 1 --last 2",
    ],
)
def test_a_value_flag_and_its_alias_given_twice_are_refused(req):
    assert "given twice" in no(req).reason


def test_a_boolean_flag_may_repeat():
    """A boolean flag carries no value; repeating it cannot smuggle one in."""
    ok("crowsnest triage -q -q")


@pytest.mark.parametrize(
    "rule, name",
    [
        # two value flags sharing a name: `--a v --b w` would be refused as "given twice"
        ({"value_flags": [{"names": ["--a"]}, {"names": ["--a", "--b"]}]}, "--a"),
        # a name that is both a boolean flag and a value flag: `--both --both=1` would pass
        ({"flags": ["--both"], "value_flags": [{"names": ["--both"]}]}, "--both"),
        # a repeated name inside one list of boolean flags
        ({"flags": ["-q", "-q"]}, "-q"),
    ],
)
def test_a_name_repeated_among_flags_and_value_flags_is_refused_at_load(rule, name):
    rule = {"match": ["cmd"], "argv": ["cmd"], "tool": "t", **rule}
    with pytest.raises(ValueError, match=rf"rule \['cmd'\].*{name!r} appears twice"):
        Profile.from_dict({"rule": [rule]})


def test_distinct_flag_names_load_unchanged():
    rule = {
        "match": ["cmd"],
        "argv": ["cmd"],
        "flags": ["-q", "--quiet"],
        "value_flags": [{"names": ["--a", "-a"]}, {"names": ["--b"]}],
    }
    [r] = Profile.from_dict({"rule": [rule]}).rules
    assert r.flags == {"-q", "--quiet"} and [v.names for v in r.value_flags] == [
        ("--a", "-a"),
        ("--b",),
    ]


@pytest.mark.parametrize("second_tool", ["close_it", "view_it"])
def test_two_rules_with_one_match_are_refused_at_load(second_tool):
    """The second would never decide a request (``rule_for`` keeps the first), so its tool,
    class or argv would silently do nothing: refused, whatever the tool names."""
    rules = [
        {"match": ["gh", "issue", "view"], "argv": ["gh", "issue", "view"], "tool": "view_it"},
        {
            "match": ["gh", "issue", "view"],
            "argv": ["gh", "issue", "close"],
            "tool": second_tool,
        },
    ]
    with pytest.raises(
        ValueError, match=r"more than one rule has the match \['gh', 'issue', 'view'\]"
    ):
        Profile.from_dict({"name": "p", "rule": rules})


def test_rules_whose_matches_only_share_a_prefix_load():
    """A longer match under a shorter one is the normal shape (``gh issue`` and ``gh issue view``)."""
    rules = [
        {"match": ["gh", "issue"], "argv": ["gh", "issue"]},
        {"match": ["gh", "issue", "view"], "argv": ["gh", "issue", "view"]},
    ]
    profile = Profile.from_dict({"rule": rules})
    assert profile.rule_for(["gh", "issue", "view", "5"]).match == ("gh", "issue", "view")


def test_every_repeated_match_is_named_at_once():
    rules = [{"match": [w], "argv": ["true"]} for w in ("a", "b", "a", "b", "c")]
    with pytest.raises(ValueError, match=r"\['a'\], \['b'\]; keep one"):
        Profile.from_dict({"rule": rules})


@pytest.mark.parametrize("match", [[], "gh", None, [""], [1], ["gh", ""], [["x"]], [{"a": 1}]])
def test_a_rule_whose_match_is_not_a_list_of_words_is_refused(match):
    """An empty match prefixes every request: a catch-all nobody means to write."""
    with pytest.raises(ValueError, match="non-empty list of words"):
        Profile.from_dict({"rule": [{"match": match, "argv": ["true"]}]})


def test_flags_must_be_a_list_of_strings():
    with pytest.raises(ValueError, match="flags must be a list of strings"):
        Profile.from_dict({"rule": [{"match": ["cmd"], "argv": ["cmd"], "flags": "--quiet"}]})


def test_a_rule_class_with_no_classes_table_is_refused_at_load():
    """An undeclared class has no gate: a typo ("W" for the gated "w") would open the rule."""
    with pytest.raises(ValueError, match="no \\[classes.NAME\\] table"):
        Profile.from_dict(
            {
                "rule": [{"match": ["x"], "argv": ["x"], "class": "W"}],
                "classes": {"w": {"requires_flag": "allow-w"}},
            }
        )


def _rule(**kw):
    return {"match": ["gh"], "argv": ["gh"], **kw}


def test_a_list_argv_and_compiling_patterns_load():
    from hatchway.policy import Rule

    r = Rule.from_dict(
        _rule(
            argv=["gh", "issue"],
            max_positional=1,
            positional_pattern="[a-z]+",
            value_flags=[{"names": ["--n"], "pattern": "[0-9]+"}],
        )
    )
    assert r.argv == ("gh", "issue")


@pytest.mark.parametrize("argv", ["gh", ["gh", 1], [], None, {"a": "b"}])
def test_an_argv_that_is_not_a_nonempty_list_of_strings_is_refused_at_load(argv):
    from hatchway.policy import Rule

    with pytest.raises(ValueError, match="argv"):
        Rule.from_dict(_rule(argv=argv))


@pytest.mark.parametrize(
    "key, bad", [("tail", "--x"), ("tail", [1]), ("argv", "x"), ("flags", "-q")]
)
def test_a_list_of_strings_field_given_a_bare_string_is_refused_for_a_file_rule_too(key, bad):
    from hatchway.policy import Rule

    with pytest.raises(ValueError, match=key):
        Rule.from_dict({"match": ["f"], "kind": "file", "root": "r", key: bad})


@pytest.mark.parametrize(
    "kw, field",
    [
        ({"positional_pattern": "("}, "positional_pattern"),
        ({"positional_pattern": 3}, "positional_pattern"),
        ({"positional_also": ["("]}, "positional_also"),
        (
            {"value_flags": [{"names": ["--n"], "pattern": "("}]},
            r"value flag \('--n',\) pattern",
        ),
        ({"positional_pattern": "a{4294967296}"}, "positional_pattern"),
        (
            {"value_flags": [{"names": ["--n"], "reject": [{"pattern": "(", "reason": "r"}]}]},
            "reject",
        ),
    ],
)
def test_a_pattern_that_does_not_compile_is_refused_at_load_naming_the_field(kw, field):
    from hatchway.policy import Rule

    with pytest.raises(ValueError, match=field):
        Rule.from_dict(_rule(**kw))


@pytest.mark.parametrize(
    "request_",
    [
        "HATCHWAY-MARK:mcp:x:expect=fake\tfake",  # a tab, not a space
        "HATCHWAY-MARK:mcp:x:expect=%22 fake",  # an expect it cannot read
        "HATCHWAY-MARK:mcp:x:class= fake",  # an empty part
        "HATCHWAY-MARK:mcp:x:expect=a:expect=b fake",  # a repeated part
    ],
)
def test_a_marker_the_gate_cannot_read_is_refused_and_nothing_runs(tmp_path, capfd, request_):
    """hatchway#99: the gate never runs the words after a marker it cannot read, and says
    why, rather than dropping the marker and deciding the rest unmarked."""
    import stat

    from hatchway import Profile, Settings, gate
    from hatchway.gate import _unreadable_mark, parse_mark

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "fake"
    tool.write_text('#!/bin/sh\necho "ran:$*"\n')
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    settings = Settings(
        path=[str(bin_dir)], config_dir=tmp_path / "c", data_dir=tmp_path / "d"
    )
    profile = Profile.from_dict({"rule": [{"match": ["fake"], "argv": ["fake"]}]})
    assert gate("fake", profile=profile, settings=settings) == 0  # the words alone run
    capfd.readouterr()
    assert parse_mark(request_).request == request_  # not read as a marker
    assert "cannot read" in _unreadable_mark(request_).reason
    assert gate(request_, profile=profile, settings=settings) != 0
    out = capfd.readouterr()
    assert "ran:" not in out.out and "marker" in out.err
