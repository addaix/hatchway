"""Serve a profile to claude.ai from your own machine: OAuth for exactly one identity, behind a tunnel.

``hatchway mcp --http`` serves on 127.0.0.1 with no authentication. claude.ai needs a public
HTTPS URL and OAuth, so this module adds the missing part (FastMCP's OAuth proxy does the
protocol: client registration, consent screen, encrypted token store) and the one rule
FastMCP leaves to the caller: **an allowlist of exactly one identity**, checked on every
request. Anyone else who signs in to the identity provider is refused, and the refusal is
logged like any other call.

The pieces, each usable alone:

- :func:`parse_allow`: ``github:<login>`` or ``google:<email>`` -> :class:`Allow`.
- :func:`identity_allowed`: the pure check of an access token's claims against it.
- :class:`OneIdentity`: the FastMCP middleware that applies it to every request.
- :func:`mk_connector`: the server (profile + provider + allowlist + persistent token store).
- :func:`connector_units`: the launchd agent or systemd user unit that keeps it running.
- :func:`funnel_line` / :func:`probe`: what to run for the public URL, and whether it answers.

The tunnel stays outside (``tailscale funnel`` or a Cloudflare tunnel): hatchway prints the
line and checks the URL, it does not manage the tunnel. The OAuth app's client id and secret are
read from the environment (``HATCHWAY_OAUTH_CLIENT_ID``, ``HATCHWAY_OAUTH_CLIENT_SECRET``) or
from ``connector.json`` in the config folder, written by ``hatchway connector --set-credentials``
(the secret is read with echo off, never as an argument).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hatchway.config import Settings, load_profile, load_settings
from hatchway.gate import _private_dir, log_call

#: the identity providers, and the claim that names the one person
PROVIDERS: Mapping[str, str] = {"github": "login", "google": "email"}
DFLT_PORT = 8799
LAUNCHD_LABEL = "org.hatchway.connector"
SYSTEMD_UNIT = "hatchway-connector.service"
CREDENTIALS_FILE = "connector.json"
ENV_ID, ENV_SECRET = "HATCHWAY_OAUTH_CLIENT_ID", "HATCHWAY_OAUTH_CLIENT_SECRET"
#: a login or an email as the providers write them: nothing a log line or a URL could be forged with
_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,99}")


@dataclass(frozen=True)
class Allow:
    """The one identity that may use the connector: a provider and who, as it names them."""

    provider: str
    who: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.who}"


def parse_allow(spec: str) -> Allow:
    """``'github:octocat'`` -> ``Allow('github', 'octocat')``; anything else is an error.

    >>> parse_allow("github:Octocat")
    Allow(provider='github', who='Octocat')
    >>> parse_allow("google:me@example.org").provider
    'google'
    """
    provider, _, who = spec.partition(":")
    if provider not in PROVIDERS or not _IDENTITY.fullmatch(who):
        raise ValueError(
            f"--allow takes one identity as <provider>:<who> with provider one of "
            f"{', '.join(PROVIDERS)} (github:<login>, google:<email>); got {spec!r}"
        )
    return Allow(provider, who)


def identity_allowed(claims: Mapping | None, allow: Allow) -> bool:
    """True only when the token's claim for this provider is exactly the allowed identity.

    Case-insensitive (both providers treat their names so); a missing or empty claim, or no
    token, is a refusal. Never a prefix or a substring match.

    >>> a = Allow("github", "octocat")
    >>> identity_allowed({"login": "OctoCat"}, a), identity_allowed({"login": "octocat2"}, a)
    (True, False)
    >>> identity_allowed(None, a), identity_allowed({"login": ""}, a), identity_allowed({}, a)
    (False, False, False)
    """
    got = (claims or {}).get(PROVIDERS[allow.provider])
    return isinstance(got, str) and bool(got) and got.casefold() == allow.who.casefold()


class OneIdentity:
    """FastMCP middleware: every request must carry the allowed identity, else it is refused.

    Built lazily as a ``fastmcp.server.middleware.Middleware`` subclass (:func:`middleware`), so
    importing this module needs no optional dependency.
    """


def middleware(allow: Allow, *, settings: Settings, token_getter=None):
    """The middleware instance enforcing ``allow``; ``token_getter`` is a test seam."""
    from fastmcp.server.middleware import Middleware

    def current_token():
        if token_getter is not None:
            return token_getter()
        from fastmcp.server.dependencies import get_access_token

        return get_access_token()

    class _OneIdentity(Middleware, OneIdentity):
        async def on_request(self, context, call_next):
            token = current_token()
            claims = getattr(token, "claims", None)
            if identity_allowed(claims, allow):
                return await call_next(context)
            log_call(
                {
                    "agent": "connector",
                    "request": f"{context.method}",
                    "decision": "refused",
                    "reason": "identity not allowed",
                    "provider": allow.provider,
                },
                settings=settings,
            )
            raise PermissionError(
                "refused: this connector serves one person, and you are not them"
            )

    return _OneIdentity()


# --- credentials and the token store ---------------------------------------------------


def credentials(
    settings: Settings, *, environ: Mapping[str, str] | None = None
) -> tuple[str, str]:
    """The OAuth app's ``(client_id, client_secret)``: the environment first, else the config file."""
    environ = os.environ if environ is None else environ
    if environ.get(ENV_ID) and environ.get(ENV_SECRET):
        return environ[ENV_ID], environ[ENV_SECRET]
    path = settings.config_dir / CREDENTIALS_FILE
    if path.is_file():
        d = json.loads(path.read_text())
        if d.get("client_id") and d.get("client_secret"):
            return d["client_id"], d["client_secret"]
    raise SystemExit(
        f"no OAuth client: set {ENV_ID} and {ENV_SECRET}, or run `hatchway connector --set-credentials`"
    )


def save_credentials(client_id: str, client_secret: str, *, settings: Settings) -> Path:
    """Write the OAuth app's credentials to the config folder, mode 0600 (backing up nothing: one small file)."""
    path = settings.config_dir / CREDENTIALS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"client_id": client_id, "client_secret": client_secret}, f)
    return path


def signing_secret(settings: Settings) -> str:
    """A random secret made once and kept (mode 0600) under the data folder: it signs the tokens
    handed to claude.ai and keys the encrypted token store, so both survive a restart."""
    path = _private_dir(settings.data_dir) / "connector-secret"
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(48))
    return path.read_text().strip()


def token_store(settings: Settings, secret: str):
    """The OAuth proxy's client storage: files, encrypted with a key derived from ``secret``."""
    import base64
    import hashlib

    from cryptography.fernet import Fernet
    from key_value.aio.stores.filetree import FileTreeStore
    from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

    folder = _private_dir(settings.data_dir) / "connector-tokens"
    folder.mkdir(mode=0o700, exist_ok=True)
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
    return FernetEncryptionWrapper(
        key_value=FileTreeStore(data_directory=folder), fernet=Fernet(key)
    )


# --- the server ------------------------------------------------------------------------


def mk_provider(allow: Allow, *, public_url: str, client_id: str, client_secret: str, **kw):
    """The FastMCP OAuth provider for ``allow.provider`` (client registration, consent, tokens)."""
    if allow.provider == "github":
        from fastmcp.server.auth.providers.github import GitHubProvider as Provider
    else:
        from fastmcp.server.auth.providers.google import GoogleProvider as Provider
    return Provider(
        client_id=client_id, client_secret=client_secret, base_url=public_url, **kw
    )


def mk_connector(
    profile: str,
    *,
    allow: Allow,
    public_url: str,
    classes=None,
    settings: Settings | None = None,
    client: tuple[str, str] | None = None,
    persistent: bool = True,
    tag: str | None = None,
):
    """A FastMCP server for ``profile`` that only ``allow`` can reach, over OAuth.

    ``classes`` as in :func:`hatchway.mcp.mk_server` (default: the profile's ``serve``, else
    reading only). ``persistent=False`` keeps the token store in memory (tests).
    """
    from hatchway.mcp import local_runner, mk_server

    settings = settings or load_settings()
    cid, csecret = client or credentials(settings)
    extra: dict = {}
    if persistent:
        secret = signing_secret(settings)
        extra = {"jwt_signing_key": secret, "client_storage": token_store(settings, secret)}
    auth = mk_provider(
        allow, public_url=public_url, client_id=cid, client_secret=csecret, **extra
    )
    load_profile(profile, settings=settings)  # fail early on an unknown profile
    return mk_server(
        profile,
        runner=local_runner(agent="connector", profile=profile),
        settings=settings,
        classes=classes,
        tag=tag,
        auth=auth,
        middleware=[middleware(allow, settings=settings)],
    )


# --- the tunnel and the service ---------------------------------------------------------


def hatchway_bin_for_service() -> str:
    """The hatchway executable a service should run (the one that is installed here)."""
    from hatchway.install import hatchway_bin

    return hatchway_bin()


def funnel_line(port: int = DFLT_PORT) -> str:
    """The line that publishes the local port on the machine's own HTTPS name (Tailscale Funnel)."""
    return f"tailscale funnel --bg {port}"


def probe(public_url: str, *, timeout: float = 8.0) -> tuple[bool, str]:
    """Whether the public URL answers like this connector: its OAuth discovery document is served."""
    url = public_url.rstrip("/") + "/.well-known/oauth-authorization-server"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # the person's own URL
            body = json.loads(r.read(65536) or b"{}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, f"{url} did not answer: {e}"
    ok = isinstance(body, dict) and "authorization_endpoint" in body
    return ok, url if ok else f"{url} answered, but not with OAuth metadata"


def connector_units(argv: list[str], *, log: Path, home: Path | None = None) -> dict[str, str]:
    """The file that keeps ``argv`` running: a launchd agent (macOS) or a systemd user unit (Linux)."""
    home = home or Path.home()
    if sys.platform == "darwin":
        args = "".join(f"<string>{a}</string>" for a in argv)
        plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{LAUNCHD_LABEL}</string>
  <key>ProgramArguments</key><array>{args}</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict></plist>
"""
        return {str(home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"): plist}
    import shlex

    unit = f"""[Unit]
Description=hatchway connector (a profile served to claude.ai, one identity)
After=network-online.target

[Service]
ExecStart={" ".join(shlex.quote(a) for a in argv)}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""
    return {str(home / ".config" / "systemd" / "user" / SYSTEMD_UNIT): unit}
