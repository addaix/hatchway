# hatchway.connector

Serve a profile to claude.ai from your own machine: OAuth for exactly one identity, behind a tunnel.

`hatchway mcp --http` serves on 127.0.0.1 with no authentication. claude.ai needs a public
HTTPS URL and OAuth, so this module adds the missing part (FastMCP’s OAuth proxy does the
protocol: client registration, consent screen, encrypted token store) and the one rule
FastMCP leaves to the caller: **an allowlist of exactly one identity**, checked on every
request. Anyone else who signs in to the identity provider is refused, and the refusal is
logged like any other call.

The pieces, each usable alone:

- [`parse_allow()`](#hatchway.connector.parse_allow): `github:<login>` or `google:<email>` -> [`Allow`](#hatchway.connector.Allow).
- [`identity_allowed()`](#hatchway.connector.identity_allowed): the pure check of an access token’s claims against it.
- [`OneIdentity`](#hatchway.connector.OneIdentity): the FastMCP middleware that applies it to every request.
- [`mk_connector()`](#hatchway.connector.mk_connector): the server (profile + provider + allowlist + persistent token store).
- [`connector_units()`](#hatchway.connector.connector_units): the launchd agent or systemd user unit that keeps it running.
- [`funnel_line()`](#hatchway.connector.funnel_line) / [`probe()`](#hatchway.connector.probe): what to run for the public URL, and whether it answers.

The tunnel stays outside (`tailscale funnel` or a Cloudflare tunnel): hatchway prints the
line and checks the URL, it does not manage the tunnel. The OAuth app’s client id and secret are
read from the environment (`HATCHWAY_OAUTH_CLIENT_ID`, `HATCHWAY_OAUTH_CLIENT_SECRET`) or
from `connector.json` in the config folder, written by `hatchway connector --set-credentials`
(the secret is read with echo off, never as an argument).

### Module Attributes

| [`PROVIDERS`](#hatchway.connector.PROVIDERS)   | the identity providers, and the claim that names the one person   |
|--------------------------------------------------------------|-------------------------------------------------------------------|

### Functions

| [`connector_units`](#hatchway.connector.connector_units)(argv, \*, log[, home, platform])   | The file that keeps `argv` running: a launchd agent (macOS) or a systemd user unit (Linux).                                                                                  |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`credentials`](#hatchway.connector.credentials)(settings, \*[, environ])               | The OAuth app's `(client_id, client_secret)`: the environment first, else the config file.                                                                                   |
| [`funnel_line`](#hatchway.connector.funnel_line)([port])                                | The line that publishes the local port on the machine's own HTTPS name (Tailscale Funnel).                                                                                   |
| [`hatchway_bin_for_service`](#hatchway.connector.hatchway_bin_for_service)()                         | The hatchway executable a service should run (the one that is installed here).                                                                                               |
| [`identity_allowed`](#hatchway.connector.identity_allowed)(claims, allow)                    | True only when the token's claim for this provider is exactly the allowed identity.                                                                                          |
| [`middleware`](#hatchway.connector.middleware)(allow, \*, settings[, token_getter])    | The middleware instance enforcing `allow`; `token_getter` is a test seam.                                                                                                    |
| [`mk_connector`](#hatchway.connector.mk_connector)(profile, \*, allow, public_url)       | A FastMCP server for `profile` that only `allow` can reach, over OAuth.                                                                                                      |
| [`mk_provider`](#hatchway.connector.mk_provider)(allow, \*, public_url, client_id, ...) | The FastMCP OAuth provider for `allow.provider` (client registration, consent, tokens).                                                                                      |
| [`parse_allow`](#hatchway.connector.parse_allow)(spec)                                  | `'github:octocat'` -> `Allow('github', 'octocat')`; anything else is an error.                                                                                               |
| [`probe`](#hatchway.connector.probe)(public_url, \*[, timeout])                   | Whether the public URL answers like this connector: its OAuth discovery document is served.                                                                                  |
| [`save_credentials`](#hatchway.connector.save_credentials)(client_id, client_secret, ...)    | Write the OAuth app's credentials to the config folder, mode 0600 (backing up nothing: one small file).                                                                      |
| [`signing_secret`](#hatchway.connector.signing_secret)(settings)                           | A random secret made once and kept (mode 0600) under the data folder: it signs the tokens handed to claude.ai and keys the encrypted token store, so both survive a restart. |
| [`token_store`](#hatchway.connector.token_store)(settings, secret)                      | The OAuth proxy's client storage: files, encrypted with a key derived from `secret`.                                                                                         |

### Classes

| [`Allow`](#hatchway.connector.Allow)(provider, who)   | The one identity that may use the connector: a provider and who, as it names them.     |
|-------------------------------------------------------------------------|----------------------------------------------------------------------------------------|
| [`OneIdentity`](#hatchway.connector.OneIdentity)()          | FastMCP middleware: every request must carry the allowed identity, else it is refused. |

### *class* hatchway.connector.Allow(provider, who)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The one identity that may use the connector: a provider and who, as it names them.

### *class* hatchway.connector.OneIdentity

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

FastMCP middleware: every request must carry the allowed identity, else it is refused.

Built lazily as a `fastmcp.server.middleware.Middleware` subclass ([`middleware()`](#hatchway.connector.middleware)), so
importing this module needs no optional dependency.

### hatchway.connector.PROVIDERS *: [Mapping](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [str](https://docs.python.org/3/builtins/stdtypes.html#str)]* *= {'github': 'login', 'google': 'email'}*

the identity providers, and the claim that names the one person

### hatchway.connector.connector_units(argv, `*`, log, home=None, platform=None)

The file that keeps `argv` running: a launchd agent (macOS) or a systemd user unit (Linux).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.connector.credentials(settings, `*`, environ=None)

The OAuth app’s `(client_id, client_secret)`: the environment first, else the config file.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.connector.funnel_line(port=8799)

The line that publishes the local port on the machine’s own HTTPS name (Tailscale Funnel).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.connector.hatchway_bin_for_service()

The hatchway executable a service should run (the one that is installed here).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.connector.identity_allowed(claims, allow)

True only when the token’s claim for this provider is exactly the allowed identity.

Case-insensitive (both providers treat their names so); a missing or empty claim, or no
token, is a refusal. Never a prefix or a substring match.

```pycon
>>> a = Allow("github", "octocat")
>>> identity_allowed({"login": "OctoCat"}, a), identity_allowed({"login": "octocat2"}, a)
(True, False)
>>> identity_allowed(None, a), identity_allowed({"login": ""}, a), identity_allowed({}, a)
(False, False, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.connector.middleware(allow, `*`, settings, token_getter=None)

The middleware instance enforcing `allow`; `token_getter` is a test seam.

### hatchway.connector.mk_connector(profile, `*`, allow, public_url, classes=None, settings=None, client=None, persistent=True, tag=None)

A FastMCP server for `profile` that only `allow` can reach, over OAuth.

`classes` as in [`hatchway.mcp.mk_server()`](hatchway.mcp.html.md#hatchway.mcp.mk_server) (default: the profile’s `serve`, else
reading only). `persistent=False` keeps the token store in memory (tests).

### hatchway.connector.mk_provider(allow, `*`, public_url, client_id, client_secret, \*\*kw)

The FastMCP OAuth provider for `allow.provider` (client registration, consent, tokens).

### hatchway.connector.parse_allow(spec)

`'github:octocat'` -> `Allow('github', 'octocat')`; anything else is an error.

```pycon
>>> parse_allow("github:Octocat")
Allow(provider='github', who='Octocat')
>>> parse_allow("google:me@example.org").provider
'google'
```

* **Return type:**
  [`Allow`](#hatchway.connector.Allow)

### hatchway.connector.probe(public_url, `*`, timeout=8.0)

Whether the public URL answers like this connector: its OAuth discovery document is served.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.connector.save_credentials(client_id, client_secret, `*`, settings)

Write the OAuth app’s credentials to the config folder, mode 0600 (backing up nothing: one small file).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### hatchway.connector.signing_secret(settings)

A random secret made once and kept (mode 0600) under the data folder: it signs the tokens
handed to claude.ai and keys the encrypted token store, so both survive a restart.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.connector.token_store(settings, secret)

The OAuth proxy’s client storage: files, encrypted with a key derived from `secret`.
