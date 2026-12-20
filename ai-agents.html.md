# For AI agents

`hatchway` ships artifacts for coding agents alongside its code. This page lists
them, says where each lives in the repository, and points at the
machine-readable copies of this documentation.

## Skills

Skills are folders holding a `SKILL.md` (the [Agent Skills](https://agentskills.io) format): a description that tells an agent when to use it and a body with the procedure. Install one into your agent with `gh skill` (any host: `--agent claude-code`, `copilot`, `cursor`, `codex`, `gemini`), or use the copy bundled in the wheel.

### `hatchway`

Connect an outside agent (a personal assistant on its own cloud VM such as Meta’s Muse, another machine’s scheduler, a phone shortcut) to the tools on this machine through one confined SSH key: `hatchway authorize` writes a forced-command authorized_keys line, the gate runs only an allowlist kept as a TOML profile, every call is logged, and a snapshot keeps the answers on disk. Use when asked to “let my assistant read my sessions”, “give my assistant access to crowsnest”, “set up a bridge”, “allow an agent to SSH in but only run X”, “forced command”, “restricted SSH key”, “lock down an agent’s access”, “what did the agent run”, “revoke the agent”, and to add a rule, a profile or a gated class. Not for exposing tools over MCP or HTTP (a different surface, not yet built).

```bash
gh skill install addaix/hatchway hatchway --agent claude-code
```

Source: [`hatchway/data/skills/hatchway`](https://github.com/addaix/hatchway/tree/HEAD/hatchway/data/skills/hatchway) (bundled with the pip package).

### `hatchway-muse`

Recognise when a task would be better handed to a personal Muse agent (Meta’s consumer agent with its own cloud VM, reachable by phone and chat) than done in a Claude Code session, pick the integration pattern that fits (hatchway SSH gate, custom MCP connector, Tailscale, a published connector, Poppy, the Gadget SDK, or Meta’s Model API for models), and write the exact prompt to paste to the agent. Use when a session meets non-code work (follow-ups, deadlines, email, calendar, bookings, purchases, monitoring prices or listings, waiting on hold, recurring digests), when the user mentions Muse, “my Meta agent”, “personal agent”, “can my assistant do this”, “hand this to my agent”, “muse connector”, “Meta Model API”, “muse-spark”, “muse-wonder”, or wants their own product reachable by personal agents.

```bash
gh skill install addaix/hatchway hatchway-muse --agent claude-code
```

Source: [`hatchway/data/skills/hatchway-muse`](https://github.com/addaix/hatchway/tree/HEAD/hatchway/data/skills/hatchway-muse) (bundled with the pip package).

The bundled skills are also on disk after `pip install hatchway`, under the package’s `data/skills/` directory; link them into an agent without network access with `skill link-skills <that directory>`.

## Instruction files

Files agents read before working in this repository.

- [`CLAUDE.md`](https://github.com/addaix/hatchway/tree/HEAD/CLAUDE.md): read by Claude Code

## Machine-readable documentation

This site publishes the same documentation in forms that fit an agent’s context window:

- [`llms.txt`](https://addaix.github.io/hatchway/llms.txt): an index of every page with a one-line description ([llms.txt](https://llmstxt.org) format)
- [`hatchway.md`](https://addaix.github.io/hatchway/hatchway.md): the whole documentation as one Markdown file
- `<page>.html.md`: a rendered Markdown twin of every page, advertised from each page’s `<head>` with `<link rel="alternate" type="text/markdown">`
- [`objects.inv`](https://addaix.github.io/hatchway/objects.inv): the Sphinx inventory: a symbol-to-URL index (`sphobjinv convert plain objects.inv -`)
