"""The connector: one identity, a refusal for everyone else, and the pieces around it."""

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from hatchway.config import Settings, load_profile
from hatchway.connector import (
    Allow,
    connector_units,
    credentials,
    identity_allowed,
    middleware,
    parse_allow,
    save_credentials,
)

pytest.importorskip("fastmcp")


def _settings(tmp_path):
    return Settings.from_mapping({}, config_dir=tmp_path / "c", data_dir=tmp_path / "d")


@pytest.mark.parametrize(
    "bad", ["", "octocat", "twitter:x", "github:", "github:a b", "github:a\nb", "github:../x"]
)
def test_allow_refuses_what_is_not_one_identity(bad):
    with pytest.raises(ValueError):
        parse_allow(bad)


def test_only_the_exact_identity_passes():
    a = Allow("github", "octocat")
    assert identity_allowed({"login": "OCTOCAT"}, a)
    for claims in (
        {"login": "octocat-evil"},
        {"login": "octoca"},
        {"email": "octocat"},
        {"login": None},
        None,
    ):
        assert not identity_allowed(claims, a)
    assert identity_allowed({"email": "Me@Example.org"}, Allow("google", "me@example.org"))


def _call(settings, claims):
    mw = middleware(
        Allow("github", "octocat"),
        settings=settings,
        token_getter=lambda: SimpleNamespace(claims=claims) if claims is not None else None,
    )
    ctx = SimpleNamespace(method="tools/call")

    async def nxt(_):
        return "ran"

    return asyncio.run(mw.on_request(ctx, nxt))


def test_the_middleware_runs_the_owner_and_logs_and_refuses_everyone_else(tmp_path):
    s = _settings(tmp_path)
    assert _call(s, {"login": "octocat"}) == "ran"
    for claims in ({"login": "mallory"}, None):
        with pytest.raises(PermissionError):
            _call(s, claims)
    lines = [json.loads(x) for x in (s.data_dir / "calls.jsonl").read_text().splitlines()]
    assert [x["decision"] for x in lines] == ["refused", "refused"]


def test_credentials_from_env_then_file(tmp_path):
    s = _settings(tmp_path)
    with pytest.raises(SystemExit):
        credentials(s, environ={})
    assert credentials(
        s, environ={"HATCHWAY_OAUTH_CLIENT_ID": "i", "HATCHWAY_OAUTH_CLIENT_SECRET": "s"}
    ) == ("i", "s")
    p = save_credentials("fid", "fsecret", settings=s)
    assert oct(p.stat().st_mode)[-3:] == "600"
    assert credentials(s, environ={}) == ("fid", "fsecret")


def test_service_unit_runs_the_command(tmp_path):
    units = connector_units(
        ["/bin/hatchway", "connector", "--allow", "github:x"],
        log=tmp_path / "l",
        home=tmp_path,
    )
    ((path, text),) = units.items()
    assert "hatchway" in text and "connector" in text and str(tmp_path) in path
    if sys.platform != "darwin":
        assert "Restart=on-failure" in text


def test_summaries_profile_drops_the_tools_that_quote_sessions():
    full = {r.tool for r in load_profile("claude-ai").rules}
    summ = {r.tool for r in load_profile("claude-ai-summaries").rules}
    assert {"session_turns", "session_ledger"} <= full
    assert summ == full - {"session_turns", "session_ledger"}


@pytest.mark.parametrize("persistent", [False, True])
def test_the_connector_builds_with_oauth_and_the_one_identity_middleware(tmp_path, persistent):
    from hatchway.connector import mk_connector

    s = _settings(tmp_path)
    server = mk_connector(
        "listening",
        allow=Allow("github", "octocat"),
        public_url="https://box.example.ts.net",
        settings=s,
        client=("id", "secret"),
        persistent=persistent,
    )
    assert server.auth is not None
    assert len(server.middleware) >= 1
