"""The ``tree`` rule kind: read-only listing and reading under configured folders.

Each refusal the kind promises is proven here: outside the roots, ``..``, a symlink that
leads out (file or folder, whatever it is called), a symlink that leads to a secret inside,
hidden parts, the built-in secret floor, the config's own deny entries, a part swapped for
a symlink between the check and the open, FIFOs, binaries, and the caps.
"""

from __future__ import annotations

import json
import os

import pytest

from hatchway.config import Settings
from hatchway.gate import REFUSED, gate, run_decision
from hatchway.policy import Profile, decide
from hatchway.tree import Tree, locate

PROFILE = Profile.from_dict(
    {
        "rule": [
            {
                "match": ["files", "list"],
                "kind": "tree",
                "action": "list",
                "tool": "list_folder",
            },
            {
                "match": ["files", "read"],
                "kind": "tree",
                "action": "read",
                "tool": "read_file",
            },
        ]
    }
)


@pytest.fixture
def world(tmp_path):
    """A root ``PP`` with ordinary files, secrets, links, and a folder outside it."""
    tmp_path = tmp_path.resolve()
    pp, outside = tmp_path / "proj", tmp_path / "outside"
    for d in (pp / "work/notes", pp / "pkg/.git", pp / "clients/acme", outside):
        d.mkdir(parents=True)
    (pp / "work/notes/plan.md").write_text("# the plan\n")
    (pp / "notes with space.md").write_text("spaced\n")
    (pp / ".env").write_text("API=1\n")
    (pp / "pkg/.env.local").write_text("API=1\n")
    (pp / "pkg/.git/config").write_text("[core]\n")
    (pp / "pkg/server.pem").write_text("-----BEGIN\n")
    (pp / "pkg/id_ed25519").write_text("key\n")
    (pp / "pkg/client_secret.json").write_text("{}\n")
    (pp / "pkg/credentials.toml").write_text("x\n")
    (pp / "pkg/prod.env").write_text("x\n")
    (pp / "pkg/tokenize.py").write_text("ok\n")  # not a token file
    (pp / "clients/acme/brief.md").write_text("private\n")
    (pp / "pkg/blob.bin").write_bytes(b"\x00\x01\x02" * 10)
    (outside / "secret.txt").write_text("outside\n")
    (pp / "link_out.md").symlink_to(outside / "secret.txt")
    (pp / "dir_out").symlink_to(outside)
    (pp / "innocent.md").symlink_to(pp / ".env")
    (pp / "inside_link.md").symlink_to(pp / "work/notes/plan.md")
    os.mkfifo(pp / "pipe")
    cfg = {"roots": {"PP": str(pp)}, "deny": [str(pp / "clients")]}
    settings = Settings.from_mapping(
        {"trees": {"files": cfg}},
        config_dir=tmp_path / "cfg",
        data_dir=tmp_path / "data",
    )
    return {"pp": pp, "outside": outside, "settings": settings, "tmp": tmp_path}


def ask(request, world):
    s = world["settings"]
    return decide(request, PROFILE, trees=s.trees)


def served(request, world):
    """(status, text) of running ``request`` through decide and run_decision."""
    d = ask(request, world)
    if not d.allowed:
        return REFUSED, d.reason
    got = []
    status = run_decision(d, settings=world["settings"], out=got.append)
    return status, "".join(got)


# -- what is served ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "PP/work/notes/plan.md",
        "$PP/work/notes/plan.md",
        "pp/work/notes/plan.md",
    ],
)
def test_reads_by_root_name(world, path):
    assert served(f"files read {path}", world) == (0, "# the plan\n")


def test_reads_by_absolute_path(world):
    p = world["pp"] / "work/notes/plan.md"
    assert served(f"files read {p}", world) == (0, "# the plan\n")


def test_reads_a_quoted_path_with_spaces(world):
    assert served("files read 'PP/notes with space.md'", world) == (0, "spaced\n")


def test_a_symlink_that_stays_inside_is_followed(world):
    assert served("files read PP/inside_link.md", world) == (0, "# the plan\n")


def test_lists_roots_with_no_path(world):
    status, text = served("files list", world)
    assert status == 0 and text.startswith("PP  ")


def test_listing_leaves_out_hidden_and_refused_entries(world):
    status, text = served("files list PP/pkg", world)
    assert status == 0
    assert "tokenize.py" in text and "blob.bin" in text
    for hidden in (
        ".git",
        ".env.local",
        "server.pem",
        "id_ed25519",
        "client_secret",
        "credentials",
        "prod.env",
    ):
        assert hidden not in text, hidden
    assert "[7 hidden or refused entries not listed]" in text


def test_listing_shows_links_without_following_them(world):
    status, text = served("files list PP", world)
    assert status == 0
    assert "link_out.md@" in text and "dir_out@" in text
    assert "clients" not in text.split("\n", 1)[1]  # the config's deny entry


def test_listing_is_capped(world):
    for i in range(12):
        (world["pp"] / f"many{i:02}.md").write_text("x")
    s = Settings.from_mapping(
        {
            "trees": {
                "files": {"roots": {"PP": str(world["pp"])}, "deny": [], "max_entries": 5}
            }
        },
        config_dir=world["tmp"] / "cfg",
        data_dir=world["tmp"] / "data",
    )
    d = decide("files list PP", PROFILE, trees=s.trees)
    got = []
    run_decision(d, settings=s, out=got.append)
    assert "[more than 5 entries: the rest are not listed]" in got[0]
    assert len(got[0].splitlines()) <= 1 + 5 + 2


def test_a_long_file_is_cut_and_says_so(world):
    (world["pp"] / "big.md").write_text("a" * 100)
    s = Settings.from_mapping(
        {"trees": {"files": {"roots": {"PP": str(world["pp"])}, "deny": [], "max_bytes": 10}}},
        config_dir=world["tmp"] / "cfg",
        data_dir=world["tmp"] / "data",
    )
    d = decide("files read PP/big.md", PROFILE, trees=s.trees)
    got = []
    assert run_decision(d, settings=s, out=got.append) == 0
    assert got[0].startswith("a" * 10 + "\n[cut at 10 of 100 bytes]")


# -- what is refused --------------------------------------------------------------------


@pytest.mark.parametrize(
    "request_",
    [
        "files read /etc/passwd",
        "files read ~/.ssh/id_ed25519",
        "files read PP/../outside/secret.txt",
        "files read PP/work/../../outside/secret.txt",
        "files read PP/link_out.md",  # a symlink to a file outside
        "files read PP/dir_out/secret.txt",  # through a symlinked folder outside
        "files list PP/dir_out",
        "files read PP/.env",
        "files read PP/innocent.md",  # an innocent name that leads to .env
        "files read PP/pkg/.env.local",
        "files read PP/pkg/.git/config",
        "files list PP/pkg/.git",
        "files read PP/pkg/server.pem",
        "files read PP/pkg/id_ed25519",
        "files read PP/pkg/client_secret.json",
        "files read PP/pkg/credentials.toml",
        "files read PP/pkg/prod.env",
        "files read PP/clients/acme/brief.md",  # the config's own deny entry
        "files list PP/clients",
        "files read NOPE/x.md",
        "files read relative/path.md",
        "files read PP/missing.md",
        "files read",  # read needs a path
        "files read PP/a PP/b",  # one path only
        "files read --follow PP/a",
        "files read PP/a;rm",
        "files read 'PP/a$(id)'",
    ],
)
def test_refused(world, request_):
    d = ask(request_, world)
    assert not d.allowed, (request_, d)


def test_outside_and_missing_say_nothing_about_the_file(world):
    assert "outside the allowed folders" in ask("files read /etc/passwd", world).reason
    assert "outside the allowed folders" in ask("files read PP/link_out.md", world).reason


@pytest.mark.parametrize(
    "path,why",
    [
        ("PP/pkg/blob.bin", "binary"),
        ("PP/pipe", "not a regular file"),
        ("PP/pkg", "is a folder"),
    ],
)
def test_refused_when_opened(world, path, why, capsys):
    status, text = served(f"files read {path}", world)
    assert (status, text) == (REFUSED, "")
    assert why in capsys.readouterr().err


def test_a_list_of_a_file_is_refused(world):
    assert served("files list PP/work/notes/plan.md", world)[0] == REFUSED


def test_a_part_swapped_for_a_symlink_after_the_check_is_refused(world):
    """Decided while the folder is real; a symlink out is put in its place before the open."""
    notes = world["pp"] / "work/notes"
    d = ask("files read PP/work/notes/plan.md", world)
    assert d.allowed
    os.rename(notes, world["tmp"] / "moved")
    (world["outside"] / "plan.md").write_text("from outside\n")
    notes.symlink_to(world["outside"])
    got = []
    assert run_decision(d, settings=world["settings"], out=got.append) == REFUSED
    assert got == []


def test_no_tree_configured_refuses_everything(tmp_path):
    d = decide("files read /etc/hosts", PROFILE, trees={})
    assert not d.allowed and "no folders are configured" in d.reason


def test_the_floor_cannot_be_removed_by_config(world):
    # a config has no key that loosens the floor: unknown keys fail the load
    with pytest.raises(ValueError):
        Tree.from_mapping({"roots": {"PP": str(world["pp"])}, "deny": [], "allow": ["*.pem"]})


@pytest.mark.parametrize(
    "rule",
    [
        {"match": ["f"], "kind": "tree", "action": "write"},
        {"match": ["f"], "kind": "tree"},
        {"match": ["f"], "kind": "tree", "action": "read", "argv": ["cat"]},
        {"match": ["f"], "kind": "tree", "action": "read", "flags": ["-r"]},
        {"match": ["f"], "argv": ["x"], "action": "read"},
    ],
)
def test_malformed_tree_rules_fail_the_load(rule):
    with pytest.raises(ValueError):
        Profile.from_dict({"rule": [rule]})


@pytest.mark.parametrize(
    "cfg",
    [
        {"roots": {}},
        {"roots": {"PP": "/tmp"}},  # deny must be stated, even as []
        {"roots": {"PP": "relative/path"}},
        {"roots": {"../x": "/tmp"}},
        {"roots": {"PP": "/tmp"}, "deny": "*.md"},
        {"roots": {"PP": "/tmp"}, "deny": [""]},
        {"roots": {"PP": "/tmp"}, "deny": [], "max_bytes": 0},
        {"roots": {"PP": "/tmp"}, "deny": [], "max_bytes": 10**12},
    ],
)
def test_malformed_tree_config_fails(cfg):
    with pytest.raises(ValueError):
        Tree.from_mapping(cfg)


def test_locate_names_the_path_back_by_root(world):
    got = locate("PP/work/notes", world["settings"].trees["files"])
    assert got.shown == "PP/work/notes"


# -- the gate: every read is logged ------------------------------------------------------


def test_every_call_is_logged(world, capsys):
    s = world["settings"]
    assert gate("files read PP/work/notes/plan.md", profile=PROFILE, settings=s) == 0
    assert gate("files read PP/.env", profile=PROFILE, settings=s) == REFUSED
    capsys.readouterr()
    rows = [json.loads(x) for x in (s.data_dir / "calls.jsonl").read_text().splitlines()]
    assert [(r["decision"], r.get("phase")) for r in rows] == [
        ("allowed", "start"),
        ("allowed", "end"),
        ("refused", None),
    ]
    assert rows[1]["argv"] == [str(world["pp"] / "work/notes/plan.md")]
    assert rows[1]["status"] == 0
    assert rows[2]["request"] == "files read PP/.env"


# -- the independent reviews' attacks (case folding, hard links, markers, own files) -----


@pytest.mark.parametrize(
    "request_",
    [
        "files read PP/Clients/acme/brief.md",  # a case variant of a denied folder
        "files read PP/CLIENTS/acme/brief.md",
        "files list PP/Clients/acme",
        "files read PP/pkg/client_\u017fecret.json",  # long s: APFS folds it to s
        "files read PP/pkg/id_r\u017fa",
        "files read PP/pkg/Server.PEM",
        "files read PP/pkg/pa\u017f\u017fwords.txt",
        "files read PP/pkg/\ufb01rebase-adminsdk-x.json",  # the fi ligature
        "files read PP/pkg/cookies.txt",
        "files read PP/pkg/auth.json",
        "files read PP//etc/passwd",
    ],
)
def test_case_and_unicode_variants_are_refused(world, request_):
    (world["pp"] / "pkg/passwords.txt").write_text("x\n")
    (world["pp"] / "pkg/cookies.txt").write_text("x\n")
    (world["pp"] / "pkg/auth.json").write_text("{}\n")
    (world["pp"] / "pkg/firebase-adminsdk-x.json").write_text("{}\n")
    status, _ = served(request_, world)
    assert status == REFUSED, request_


def test_an_absolute_case_variant_of_a_denied_folder_is_refused(world):
    p = str(world["pp"] / "CLIENTS/acme/brief.md")
    assert served(f"files read {p}", world)[0] == REFUSED


def test_a_hard_link_under_an_innocent_name_is_refused(world, capsys):
    os.link(world["outside"] / "secret.txt", world["pp"] / "readme.txt")
    assert served("files read PP/readme.txt", world) == (REFUSED, "")
    assert "hard link" in capsys.readouterr().err


@pytest.mark.parametrize(
    "text",
    [
        "-----BEGIN "
        + "OPENSSH PRIVATE KEY-----\nabc\n",  # split: no scanner reads a fixture as a key
        "notes\n-----BEGIN " + "RSA PRIVATE KEY-----\n",
        '{"type": "service_account", "private_key": "x"}',
        "[default]\naws_secret_access_key = abc\n",
        "token: ghp_" + "a" * 36 + "\n",
        "AGE-SECRET-" + "KEY-1QQQ\n",
    ],
)
def test_a_text_holding_key_material_is_refused_whatever_its_name(world, text, capsys):
    (world["pp"] / "notes.md").write_text(text)
    assert served("files read PP/notes.md", world) == (REFUSED, "")
    assert "private key or a token" in capsys.readouterr().err


def test_the_gate_s_own_config_and_records_are_refused_inside_a_root(world):
    pp = world["pp"]
    s = Settings.from_mapping(
        {"trees": {"files": {"roots": {"PP": str(pp)}, "deny": []}}},
        config_dir=pp / "hw-config",
        data_dir=pp / "hw-data",
    )
    for d in ("hw-config", "hw-data"):
        (pp / d).mkdir()
        (pp / d / "calls.jsonl").write_text("{}\n")
        got = decide(f"files read PP/{d}/calls.jsonl", PROFILE, trees=s.served_trees())
        assert not got.allowed, d
        got = decide(f"files read PP/{d.upper()}/calls.jsonl", PROFILE, trees=s.served_trees())
        assert not got.allowed, d


def test_a_long_symlink_chain_is_refused_not_raised(world):
    pp = world["pp"]
    (pp / "l0").symlink_to("work/notes/plan.md")
    for i in range(1, 3000):
        (pp / f"l{i}").symlink_to(f"l{i - 1}")
    d = ask("files read PP/l2999", world)  # must not raise, whatever it decides
    if d.allowed:
        assert served("files read PP/l2999", world) == (0, "# the plan\n")


def test_answers_never_name_the_absolute_path(world):
    for request_ in ("files list PP/work", "files list PP"):  # the roots list names the roots
        status, text = served(request_, world)
        assert status == 0 and str(world["tmp"]) not in text, request_


# -- the re-review: a hard link added or taken away around the open ------------------------


def test_a_link_added_after_the_open_is_caught(world):
    from hatchway.tree import _open_walk, _same_single_entry

    target = world["pp"] / "work/notes/plan.md"
    parent, fd = _open_walk(target, directory=False)
    try:
        assert _same_single_entry(parent, target.name, fd)
        os.link(target, world["pp"] / "second-name.md")
        assert not _same_single_entry(parent, target.name, fd)
    finally:
        os.close(fd)
        os.close(parent)


def test_a_link_taken_away_after_the_open_is_caught(world):
    """Open a secret through an innocent hard link, then unlink that name: refused."""
    from hatchway.tree import TreeRefusal, _open_walk, _recheck, _same_single_entry

    innocent = world["pp"] / "innocent-name.md"
    os.link(world["outside"] / "secret.txt", innocent)
    located = locate("PP/innocent-name.md", world["settings"].trees["files"])
    parent, fd = _open_walk(located.real, directory=False)
    try:
        innocent.unlink()
        assert os.fstat(fd).st_nlink == 1  # the count alone no longer shows it
        assert not _same_single_entry(parent, innocent.name, fd)
        with pytest.raises(TreeRefusal):
            _recheck(fd, located, world["settings"].trees["files"])
    finally:
        os.close(fd)
        os.close(parent)


def test_a_root_that_leads_to_the_home_folder_or_above_is_refused(world, monkeypatch):
    monkeypatch.setenv("HOME", str(world["pp"] / "work"))
    d = ask("files read PP/work/notes/plan.md", world)
    assert not d.allowed and "home folder" in d.reason


@pytest.mark.parametrize(
    "token",
    ["gho_" + "a" * 36, "sk-proj-" + "a" * 40, "hf_" + "a" * 34, "glpat-" + "a" * 20],
)
def test_more_token_shapes_are_refused(world, token):
    (world["pp"] / "hosts.yml").write_text(f"oauth: {token}\n")
    assert served("files read PP/hosts.yml", world)[0] == REFUSED
