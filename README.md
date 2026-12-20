# hatchway

A narrow, logged opening through which an outside agent reaches your tools.

```bash
pip install hatchway
hatchway authorize "ssh-ed25519 AAAA... my-agent" --agent assistant --from 100.101.102.103   # one confined key
hatchway check "crowsnest triage"                                     # what the gate would do
```

An agent that lives somewhere else (a personal assistant on its own cloud VM, another machine's scheduler, a phone shortcut) gets one SSH key. That key can do exactly one thing: run `hatchway gate`, which reads the requested command line, checks it against a **profile** (an allowlist kept as a TOML file), logs the call, and runs the allowed command directly, never through a shell. Anything not in the profile is refused with a reason.

It is the "reach in" half of connecting an outside agent to the tools on your machine, with no new server, no open port and no new dependency: OpenSSH already has forced commands, and hatchway is the policy and the bookkeeping around one.

## What you get

- **An allowlist as data.** A rule names the words the agent sends, the command that actually runs (with fixed arguments the agent cannot remove, such as `--no-verify`), and exactly which flags and names it may add. Names are checked against a pattern and passed after `--`, so they can never be read as options. Shell characters are refused outright. A value flag given twice (`--note a --note b`) is refused: the target command might keep the first value, the last, or both, and the profile's author checked only one. A flag without a value (`-q`) may repeat. A rule that carries the same flag name twice (two value flags sharing a name, or a name that is both a flag and a value flag) is refused when the profile loads, and `hatchway check-profile` reports it in a private profile (and exits 1); so are two rules of one file with the same `match` (only the first would ever decide a request) and a `match` that is not a non-empty list of non-empty words (an empty one would prefix every request). A key that its table does not know is refused too, naming the key and the table with the nearest known key (`require_flag` would otherwise leave a class with no gate, `rejects` a value flag without its refusals); each file is checked before `extends` merges it, so a refusal names the file it is in. `hatchway check`, `help` and the gate answer a refused profile in one line (the gate tells the agent only that the profile does not load, and logs why).
- **A confined key.** `hatchway authorize` writes one `authorized_keys` line with `command="hatchway gate --agent NAME"`, `restrict` (no shell, no port, agent or X11 forwarding, no pty), and `from=` set to what you pass as `--from`: the agent's own address (what `tailscale ip -4` prints on its machine), so the key works from that one machine even if sshd is reachable elsewhere. `--from tailnet` admits every node of the tailnet (shared-in devices too) and `--anywhere` removes the restriction; both are warned about, and the command refuses to run without one of the three. `hatchway check-keys` lists the gate's lines in `authorized_keys` that admit more than one machine. It keeps every other line, backs the file up first, and is idempotent. `hatchway revoke --agent NAME` takes it out.
- **A log of every call** in `~/.local/share/hatchway/calls.jsonl`: when, which agent, from where, what was asked, allowed or refused, exit status. Never the output. `hatchway log` shows the tail. `hatchway audit --out audit.html` renders it as one self-contained page a phone can read (no script, nothing loaded): who changed what and when, newest first and grouped by day, one row per allowed request of a class other than `read` (its start and end lines paired, a non-zero exit marked failed, a start with no end marked so); reads and refusals behind a checkbox; `--since 24h` or a date (default 7d), `--all` for the whole log. Every field is escaped and each unprintable character in it shown as `�`, the file is written mode 0600 as a new file (a symlink at `--out` to a regular file is replaced, not followed; anything else already there is refused, and `--out -` is stdout), and only an identity this machine's MCP server authenticated (the `auth=` part of the logged client) names who made a call: anything else, what a caller said about itself, is shown as an unchecked claim beside the word unattributed.
- **Gated classes.** A rule can belong to a class that stays off until a flag file exists. The bundled profile's `dispatch` class (starting a Claude Code session) needs both `~/.config/hatchway/allow-dispatch` and a list of directories it may start sessions in.
- **A snapshot for pulling instead of waiting.** `hatchway snapshot` runs the profile's snapshot requests (through the same allowlist) and writes the answers atomically to `~/.local/share/hatchway/out/`, with an `index.json`. The agent reads them through the gate (`snapshot triage.md`) without waiting for anything to run. `hatchway schedule --every 300` keeps them fresh: as a [whenthen](https://github.com/thorwhalen/whenthen) job when whenthen is installed, else with launchd (macOS) or a systemd user timer (Linux). `hatchway schedule --status` says which, and its state.
- **Skills for the agents that set it up.** `hatchway install-skills` links the bundled skills into one or more Claude Code homes.

## The bundled profile: `claude-fleet`

For a machine running Claude Code sessions watched by [crowsnest](https://github.com/thorwhalen/crowsnest) (live sessions) and [openloops](https://github.com/thorwhalen/openloops) (what sessions left owed or blocked). `hatchway help` prints it, and it is what the agent gets when it sends `help`:

| Request | Runs |
|---|---|
| `crowsnest [--brief\|--json]` | the roster across every configured Claude home |
| `crowsnest triage [-q] [--json]` | what needs you, what is safe to close, what is working |
| `crowsnest show\|turns\|recap\|brief NAME` | one session (show and turns quote its transcript) |
| `crowsnest ledger [NAME...]`, `groups`, `synopsis GROUP`, `questions`, `lineage`, `report` | the rest of crowsnest's read side |
| `ol`, `ol owed`, `ol blocked`, `ol dashboard` | openloops; `owed` and `dashboard` always with `--no-verify` (verify predicates are commands taken from issue bodies, and a remote request never runs them); `blocked` runs no predicate, so it takes no such flag |
| `snapshot [FILE]` | list or print the snapshot files |
| `crowsnest spawn NAME --cwd DIR --prompt TEXT` | **gated**: starts a session on `sonnet`, in a directory under the dispatch roots |

Nothing in it kills, reaps, messages or writes into a running session.

To change it for one machine, copy `hatchway/data/profiles/claude-fleet.toml` to `~/.config/hatchway/profiles/<name>.toml`, edit it, and set `profile = "<name>"` in `~/.config/hatchway/config.toml` (or pass `--profile <name>` to `authorize`, which puts it in that key's forced command).

## The second transport: MCP

The same profile can be served as MCP tools, for an agent that speaks MCP but cannot open SSH (a claude.ai custom connector, so also the Claude app's voice mode; Claude Desktop; another machine's MCP client). One tool per rule: its `tool` name, its flags and names as typed parameters, its `help` as the description. Every call is turned back into the request words and goes through the gate, so it is decided, logged and locked exactly as an SSH call is.

**The caller may not be present.** A connector call can come from an autonomous client (a proactive agent app, a scheduled task) that runs with nobody watching, after reading mail and web pages anyone can write. So a call over MCP is not the same as "the account's owner is asking": a rule that writes (a `write` class, anything with a side effect) must not rely on the caller being present to notice or confirm, and should be reachable over MCP only when the profile's own checks (a value pattern, a flag file, a lock) are enough on their own. Whether a given client honours a per-tool approval setting is that client's business, not a lock this gate can count on.

Over MCP a class that is not `read` can be held back by a flag: `[classes.NAME] mcp = "flag"` refuses its tools until the file `allow-mcp-NAME` exists in the config folder (read at each call, so removing it switches the class off at once), `"off"` never serves it, `"on"` leaves it to the gate's own checks, `"confirm"` asks a person at each call (below). A class that says nothing follows `[mcp] default` in `config.toml` (`on`, the long-standing behaviour, or `flag` to hold back every write class on that machine whose profile states no mode, until its flag exists; the bundled profiles state a mode for each write class, e.g. `taskdone`'s `task_report` is `on`). The bundled `dispatch` class, which starts an agent with your permissions, says `flag`: it needs `allow-mcp-dispatch` besides its own `allow-dispatch`. A profile that extends another can tighten a class's `mcp` mode, never loosen one the base stated, and cannot move a rule into a freer class. This is *off by flag*, a standing switch that only a person on the machine can set; it is not a confirmation of each call, so a class with the flag present is open to an autonomous client. `mcp = "confirm"` is that per-call mode: the server asks an injected `confirmer(question) -> bool` (`mk_server(..., confirmer=...)`, a plain synchronous function: an async one is refused, so MCP elicitation needs a sync bridge, which hatchway does not supply) before each call, with the class and the whole call as the question (each word shell-quoted, printable only, a long value cut with the cut said; the text bound for stdin is shown only as a length; a call too long to show is refused, never cut). It fails closed: no confirmer wired, a `False` (or anything but `True`) or a confirmer that raises refuses the call, and no flag file stands in for the person. It sits between `on` and `flag` (a child profile may tighten `confirm` to `flag` or `off`, never loosen it to `on`), and the machine's `[mcp] default` may be `confirm`. Which MCP clients honour elicitation is unverified, so hatchway wires no confirmer itself. The mode is enforced by the MCP server from its own copy of the profile: a raw SSH caller never meets it, as with `flag`. If the confirmer reaches out of the machine (a push service), the question goes with it. A call that comes through `hatchway mcp` (the local runner) is logged with `"via": "mcp"` and, when the MCP client identifies itself, a `"client"` field (the authenticated client id as `auth=`, what the client claims as `claimed=`, its user agent as `ua=`): data the client supplied, never a decision input. A call through `ssh_runner` carries neither by default, since the far gate sees only sshd's environment; `ssh_runner(..., mark=True)` (`hatchway mcp --ssh HOST --mark`) leads the request with one marker word (`HATCHWAY-MARK:mcp:<client>:expect=<match>:class=<class>:mode=<mode>`, each part percent-encoded, at most 1024 characters) that the far gate strips before it decides anything. It logs the same `via`, and the label as `relayed_client`, never `client`: over SSH a label is what the caller *claims* (anyone holding the key can write `auth=...`), never an authenticated id. `expect` is the `match` of the rule the tool was built from, and it can only refuse: the far gate decides with its own profile, so a request it would decide with another rule is refused rather than run: a longer write rule that only the far profile has, under a served read rule, and equally a shorter, broader rule when the far profile lacks the tool's own (profiles that drift apart refuse, they never run something else). A second part, `class=<name>`, is the class of that rule and works the same way: a far profile that files the same `match` under another class (whose MCP mode this server never applied, since only it enforces modes) refuses the request. A third part, `mode=<mode>`, is the MCP mode (`on`, `confirm`, `flag`, `off`) the tool serves the rule in: the far gate works out its own (its class's `mcp`, else this machine's `[mcp] default`; a `read` rule is always `on`) and refuses the request when it differs, so a far profile that keeps the class name but sets another `mcp` mode, or a machine whose default differs, is caught. The refusal never names the far mode. The local runner passes the same checks in `HATCHWAY_EXPECT`, `HATCHWAY_CLASS` and `HATCHWAY_MODE`. Without `--mark` the far gate checks none of this: over SSH the expected rule, class and mode travel only in the marker word, so an unmarked `ssh_runner` (the default) leaves the far gate to decide with its own profile alone, and a request its profile decides with another rule than the tool's is run. Turn `--mark` on only once the far gate runs this release or later: a gate without the marker refuses every marked request, and one with the marker but older than `expect` logs the rule as part of the label, under `client` as before this release, and does not check it. A gate that knows `expect` but not `class` (or `class` but not `mode`) refuses every request that carries it, so update the far gate before the server. A gate behind sshd ignores the `HATCHWAY_*` environment variables the local runner sets (an `AcceptEnv` or a key's `environment=` could pass them), and the local runner passes the gate no `SSH_*` variable.

```bash
pip install 'hatchway[mcp]'
hatchway mcp --profile claude-ai --list                    # the tools, with their signatures
hatchway mcp --profile claude-ai --http 8799               # serve on 127.0.0.1:8799/mcp
hatchway mcp --profile claude-ai --ssh me@laptop --identity key   # each call through that machine's gate
```

```python
from hatchway.mcp import fan_out, mk_server, routed_runner, ssh_runner, with_fallback

server = ssh_runner("root@127.0.0.1", identity="key")  # this machine, as another user
laptop = ssh_runner(
    "me@127.0.0.1", identity="key", ssh=("ssh", "-T", "-p", "2222")
)  # through a tunnel
runner = routed_runner(server, {"crowsnest": with_fallback(laptop, server)})
# or ask every machine at once and merge, each row tagged [laptop] / [server]:
runner = routed_runner(server, {"crowsnest": fan_out({"laptop": laptop, "server": server})})
app = mk_server("claude-ai", runner=runner, auth=..., classes=("read", "handoff")).http_app()
```

The *runner* is the seam: `local_runner` runs the gate on this machine; `ssh_runner` sends the request to a key whose forced command is the gate, so a server process running as its own account reaches tools it holds no credentials for. `pinned_ssh_runner` is `ssh_runner` as a connector on a server should use it: the far host's key checked against a pinned `known_hosts`, no prompt, a stalled far end dropped in about ten seconds, and an optional `port` for the reverse tunnel a machine keeps to the server. `routed_runner` sends a request to the runner of the longest leading words it matches (`"crowsnest"`, `"crowsnest intent"`); `with_fallback` asks a second machine only when the first cannot be reached; `fan_out` asks several machines in parallel and merges their answers, each line tagged with its machine, and names on its own line any machine that did not answer, so a partial list never reads as a whole one. Use it for reads only: a request that changes something goes to one runner. Two more combinators are for a request only one machine can carry out: `first_to_accept` (reads) asks every machine at once and answers with the first that accepts (exit 0), else names each machine and why; `probe_then_send` (writes) first asks every machine a read-only probe, sends the request only when exactly one said yes and every other was checked (it answered the command's own "not here" status), and otherwise sends nothing and says which machines said what (it takes the server's `profile` and the `classes` it offers, as `mk_tools` does, and refuses when built a probe rule of a class the server does not offer; it checks the probe before any machine is asked as a tool's own call is checked: its words must be the probe rule's, and the rule's class served over MCP; a probe function that raises or gives no text is a refusal; with `ssh_runner(mark=True)` or a local runner each machine's gate checks the probe's rule, class and mode too). Both take the exit statuses that mean "not here" and "refused" as arguments, since they belong to the command. A rule with `withhold = true` keeps its arguments out of the gate's log (search words, a conversation's reference naming the person written to): the log keeps the rule's words and the request's length, and a refusal's reason with the arguments masked. A rule's `reply` (a template over `{out}`, the command's output) shapes a successful answer for these transports, as `post_handoff` does to return a line to paste into Claude Code. Authentication is the job of whoever serves it on a network (`auth=` goes to `FastMCP`). Only the classes you name are offered (default: `read`). Long answers are paged: every tool takes `offset`, and the answer says where to resume. `tag=` (CLI `--tag`) is the name the client knows the connector by: every tool's description starts with it and the instructions say to search for it, because a client holding many tools may offer some only through a tool search.

**A gateway may sit in front, never in place of the gate.** An MCP gateway (Cloudflare MCP server portals, agentgateway, Kong AI Gateway, MetaMCP) can put identity and per-user tool sets in front of `hatchway mcp --http`, with no change here. It decides which whole tools a caller may use; the gate decides the argv (fixed arguments, a pattern on each name, no shell, a flag file for a gated class) and still has to run behind it.

**The `claude-ai` profile** is no longer bundled: it ships in the product package `bosun-fleet`, which registers its profile directory through the `hatchway.profiles` entry point, so `--profile claude-ai` resolves by name once that package is installed. It is shaped for a conversation, typed or spoken, and extends the bundled `chantey` and `beaconry` fragments. A machine adds what only it has in a private profile that starts with `extends = "claude-ai"`; any package can contribute profiles the same way.

**Bundled fragments** (extended by a product profile, never served alone) and the classes they add:

| Fragment | Class | What it offers |
|---|---|---|
| `beaconry` | `read`, `alerts_write` | the monitoring notice history; acknowledge and silence (reversible, audited) |
| `chantey` | `listen` | steer the media player |
| `taskdone` | `task_report` (gated: flag file `allow-task-report`) | `task_done`: report a manual task's outcome (`done`, `blocked`, `needs-owner`; a capped note with the last two) through `ol done --by browser`. It reports and closes nothing itself: the task's own check decides, on the machine that runs checks. A machine narrows the task id to its own repositories with `[[narrow]]` |

**The bundled `listening` profile** is a connector for steering a media player and nothing else: the nine `audio_` tools (`audio_list`, `audio_play`, `audio_pause`, `audio_resume`, `audio_next`, `audio_previous`, `audio_seek`, `audio_set_speed`, `audio_status`), through the machine's `chantey` command. Its rules live in the shared `chantey` fragment, which a product profile such as `claude-ai` can extend too, so they are said once. A profile may name the classes a bare connector offers (`serve = ["read", "listen"]`); `hatchway mcp --profile listening` therefore offers all nine, and `--classes` still overrides. It serves one account: the player's data is that account's.

## Configuration

`~/.config/hatchway/config.toml`, every key optional:

```toml
profile = "claude-fleet"
path = ["~/.local/bin"]           # where the commands live (sshd's PATH is minimal)
timeout = 120
busy_wait = 30                    # seconds a concurrent call queues before it is answered busy (0 to 300)
busy_queue = 4                    # calls per agent that may wait at once
[roots]                           # extra directories file rules may serve, by name
[dispatch]
roots = ["~/projects"]            # where a gated spawn may start a session
[snapshot]
to = ""                           # optional private copy: a local dir or host:path
```

## Reading folders: the `tree` rule kind

A rule of kind `tree` lets the agent list a folder or read a text file anywhere under folders this machine names, read-only, and nowhere else. The rule says only what it does; the folders, a deny list and the caps are the machine's, in its `config.toml`:

```toml
# in a profile
[[rule]]
match = ["files", "read"]
kind = "tree"
action = "read"          # or "list" (with no path: the folders themselves)
tree = "files"           # the config table below (default "files")

# in config.toml
[trees.files]
roots = { PP = "~/projects" }        # a path is PP/sub/file, $PP/sub/file, or absolute
deny = ["~/projects/clients", "*recordings*"]
max_bytes = 524288                   # a longer file is cut, and says so
max_entries = 500
```

With no `[trees.NAME]` table every tree rule is refused. A path is refused when it contains `..`; when the path as asked or the path it resolves to lies outside every root (so a symlink that leads out is refused, whatever it is called); when either has a hidden part (`.env`, `.git`, `.ssh`) or a name on the built-in floor (keys and certificates, `id_*`, `*secret*`, `*credential*`, `*password*`, token files, `*.env`); and when the config's own `deny` names it (a name glob, a path glob below a root, or an absolute folder). The config can add to the floor, never remove from it. The file is then opened one part at a time with `O_NOFOLLOW`, so a folder swapped for a symlink after the check is refused, not followed; only a regular text file is read (no FIFO, device or binary). A listing never follows a link and leaves out hidden and refused entries, saying how many. Every call is logged like any other.

## Gates and `extends`

A profile that extends another can add a gate (`requires_flag`) to an ungated class, never drop one, and never rename one: a gate's name is fixed by the base, so the base's flag file keeps unlocking the class. Restating the same name is fine; a different one is refused at load.

## Narrowing a rule

A private profile that extends another can narrow one of its rules by `tool` without copying it, so a fix to the bundled rule still reaches the machine:

```toml
extends = "claude-ai"
[[narrow]]
tool = "read_issue"
positional_pattern = "[0-9]{1,5}"
[[narrow.value_flags]]
names = ["--repo"]
pattern = "myorg/[A-Za-z0-9_.-]+"
```

Only patterns may be narrowed (a rule's positional pattern and its value flags' patterns); `argv`, flags and class are inherited. A narrowing is kept as one more pattern beside the rule's own (a value must fullmatch every one), so it can only remove what the rule allowed, whatever the new pattern says, and the "did you mean" hint still reads the rule's names. A `[[narrow]]` that names no rule, carries anything but patterns, or holds a pattern that is not a valid expression is refused when the profile loads. Narrowing keeps a fix to the bundled rule reaching the machine; it does not stop the same profile from replacing a rule with `[[rule]]`. `hatchway check-profile` lists each `[[narrow]]` as an informational finding. A `[[narrow]]`'s `tool` and each `drop = [...]` name are the names the MCP server shows (a rule's `tool`, else its words joined by `_`, every other character but letters, digits and `_` also becoming `_`). A `drop` is refused when the profile loads if it names no tool of the profile it extends, if a `[[rule]]` of the profile serves the dropped match again under another name, or if the profile has no `extends`: a name that names no tool never loads with the tool it meant to take away still served. A rule restated under the same name, or a new rule that takes the dropped name, replaces it as written. What a profile changes of what it extends (a rule it drops, narrows or restates) is carried up through every profile that extends it: a profile that extends a list of bases, in which another base serves such a rule in another form (as it was before the change, say), is refused when it loads until it drops the rule again or restates it with `[[rule]]` (a `[[narrow]]` is not enough), so a list cannot undo a drop, a narrow or a restatement. Rules are compared as written. Bases that merely override each other on a rule neither of them changed still merge in order. A `drop` removes a rule, not a request: a wider rule of the profile's own can still allow what the dropped rule did, and `hatchway check-profile` says so (`drop-still-allowed`) when the dropped rule's bare words are still allowed (it does not try arguments).

## A reverse tunnel for a machine nobody can reach

A laptop behind NAT, or a server that is not on your tailnet, can still serve the gate to a server's MCP transport: `hatchway tunnel --to SERVER --port 2222` writes and loads a launchd agent (macOS) or a systemd user unit (Linux) that keeps `ssh -N -R 127.0.0.1:2222:127.0.0.1:22 SERVER` up (restarted after 30 s if it drops; on Linux it runs while you are logged in, so run `loginctl enable-linger $USER` to keep it after logout, and run `ssh SERVER true` once by hand first: the job is non-interactive, so an unknown host key or a passphrase-locked key makes it fail silently every 30 s). `--status` says whether the job is installed here, whether the far end is listening on the server (`nc` there, else its socket list; `null` means it could not tell; the probe runs as `sh -c`, so a csh or tcsh login shell is fine, and a login banner is not read as a socket list or as `nc`'s answer: the probe's marks carry a token made for that one run; the probe opens no port forward and no shared master of its own), where it is bound (`bound`, from `ss` or `netstat` on the server) and whether that reaches beyond loopback (`exposed`); it reads the ssh configuration again (`config_forwards`, `config_error`), since the job re-reads it on each restart, and exits 1 when the far end is down, exposed, or listening where the binding could not be read, or when the configuration now adds forwards. The install (once it has loaded a job; on a reinstall, the old job's forward too) and `--remove` (with the ssh written in the job, when it still exists) also ask an old shared master connection to drop this tunnel's forward (`ssh -O cancel`, result ignored), which a job installed before `ControlPath=none` may have left holding the server's port (as root, with a `ControlPath` in a shared folder such as `/tmp` that has no `%u` in it, that cancel can also drop another local account's identical forward: give your ssh configuration a per-user `ControlPath`, or run the tunnel as a normal user). `--remove` stops it and deletes its files; `--dry-run` prints the files and changes nothing, after the same checks the install makes (`ssh -G`, which `--status` also runs, executes any `Match exec` command in your configuration). The install refuses an ssh host entry that adds its own forwards, or sets `ClearAllForwardings yes`, `Tunnel` or `ForkAfterAuthentication yes`, and one `ssh -G` cannot read (an ssh before OpenSSH 6.8 or Dropbear has no `-G`; read with the ssh the job runs and its options; the job never shares a master connection): use another alias, or `user@host`. `--status`, `--remove` and a reinstall run the ssh written in the job only for one plain user in their own home (real, effective and saved user ids equal and not root, and the same for group ids; `HOME` that user's home), and only from a regular file; a systemd unit counts only when its text is exactly what hatchway writes for the ssh it names, and no drop-in folder or unit of the same name exists in any user unit folder (hatchway does not try to read a unit the way systemd does); the install refuses an ssh whose path systemd would not run as written, or might not (not absolute or not normalized, a `$`, backslash, quote, control character or byte that is not UTF-8, and, for margin, a glob character); as root, or under `sudo -u` with someone else's `HOME`, they use the ssh on `PATH`. As root, the install, `--remove` and `hatchway schedule` refuse to write or delete a job file in a folder another user owns or can redirect (`sudo` without `-H` keeps your `HOME`): use `sudo -H`, or run it as that user. That check trusts the owner and mode bits each folder reports: an access control list that lets another user write a folder (macOS `chmod +a`), or a FUSE mount with `allow_other` that reports root as owner, is not seen.

**As root**, every command that writes or runs something (`setup`, `schedule`, `snapshot`, `authorize`, `revoke`, `install-skills`, `profile`, `tunnel`, `mcp`, `connector`, `audit`; not the gate, whose environment comes from sshd) first refuses an environment that may be another user's: `HOME` must be root's home exactly as written (`sudo` without `-H` keeps yours; a link to it is refused too), and no variable may move a folder hatchway or whenthen uses (`HATCHWAY_*` or `WHENTHEN_*` ending in `DIR`, `HOME`, `PATH` or `FILE`) or have already shaped the interpreter (`PYTHONPATH`, `PYTHONHOME`, `PYTHONUSERBASE`, `PYTHONSTARTUP`). It then drops the rest of the caller's environment (`su` without `-` keeps that user's `PATH`, `XDG_*` and `CLAUDE_CONFIG_DIR`) and runs with root's own: root's `HOME`, a `PATH` of the folder of hatchway's interpreter, root's `~/.local/bin` and the system folders, `XDG_RUNTIME_DIR=/run/user/0` when it exists, a fixed locale, and only these from the caller: whenthen's task variables, `HATCHWAY_TZ`, the connector's `HATCHWAY_OAUTH_CLIENT_ID` and `_SECRET`, `SSH_AUTH_SOCK`, `TERM` and the proxy variables. So the config's tool folders, the commands the snapshot runs, `systemctl` and the job whenthen saves all see root's; a tool found only on your own `PATH` is not found (install it for root, or run as that user). Use `sudo -H` or `su -`: `su` without `-` stays unsafe for anything run as root, hatchway or not. A dry run of the schedule writes nothing, not even whenthen's intent, and says when the stored intent runs another command than the bundled one.

Security: the tunnel asks the server to bind loopback only, which the server honours unless its `sshd_config` has `GatewayPorts yes` (`sshd -T | grep -i gatewayports` shows it; `--status` reports it as `exposed`), but anyone who can log in on the server can open that port, and it reaches this machine's whole sshd, not only the gate: what protects you is the confined key (`restrict`, the forced command), not the port, and no other key or password login should work for that account. `from=127.0.0.1,::1` limits the key to connections that start on this machine, which is where a tunnelled connection comes from. Authorise the key for the tunnel's source address, which is loopback on the server: `hatchway authorize KEY --agent NAME --from 127.0.0.1,::1`. Do not enable `GatewayPorts` on the server.

## Changing a private profile

`hatchway profile apply PATCH.toml --expect-allowed allowed.txt --expect-refused refused.txt [--flag NAME]` merges a file of `[[rule]]` (and `[classes.NAME]`) tables into this machine's private profile, replacing a rule by its `match` exactly as `extends` does, then decides every request in the two files (one per line) and compares. It is a dry run, computed in a scratch copy of the config folder, unless you add `--apply`; an apply backs the profile up first and puts it back, and removes a flag it created, when any answer is wrong. `--flag NAME` creates the flag file `allow-NAME` that a gated class needs. The exit status is 0 when every expectation held, 1 when one did not, 2 when the patch cannot be merged. A reviewer reads the patch and the two request files, not a script.

## The security model, in one paragraph

What the key can do is the profile, so read it before you authorise a key. Read commands still send what they read to wherever the agent runs: `crowsnest show` quotes your sessions' transcripts, so authorise only an agent you would show them to. Keep the `from=` restriction. If the agent joins your Tailscale tailnet, give it a policy that allows **only TCP port 22** to the machines it serves and **no Tailscale SSH rule**: Tailscale SSH authenticates by tailnet identity and never reads `authorized_keys`, so it would bypass the gate entirely. `100.64.0.0/10` is also ordinary carrier-grade NAT space, so pass the agent's own tailnet address as `--from` (`--from 100.x.y.z`; `--from tailnet` is the whole range and `check-keys` warns about it). Leave dispatch off until you have watched the log for a while: a session it starts runs code as you. The bundled rule pins `--model sonnet` and `--permission-mode default` (the session asks before acting), refuses a prompt that starts with `-`, and starts sessions only under the directories you list.

Also built in: the commands run with an allowlisted environment (nothing the connecting client can set reaches them beyond `LANG`), in their own process group so a timeout stops their children too, one call at a time per agent (a concurrent call queues for up to `busy_wait` seconds, 30 by default, up to 300, and is then refused with exit 75; at most `busy_queue` calls per agent wait at once, 4 by default, and one more is refused at once; the wait is logged as `waited`, and an allowed call's `seconds` includes it), and every allowed call is logged before it runs, so a dropped connection still leaves its line.

A rule that publishes text through `correspond send` (an issue, a comment) belongs with `--require-check` in its `argv`: without it `correspond send` falls back to a no-op publication check when the host's config names none. The flag needs correspond 0.0.57 or later; an older correspond rejects the unknown flag, so the rule fails closed rather than skipping the check. (The `claude-ai` profile's `create_issue` and `comment_issue` rules already carry it.)

## Friction from a conversation

When something in a claude.ai conversation is awkward, slow, wrong or refused, the owner says so ("that's annoying", "note that friction") and the conversation files it where fixes are picked up, instead of it being forgotten when the call ends. The `claude-ai` profile's instructions send it to a capture pile: `pile_capture` with the label `friction`, the owner's words, then one line naming the tool or answer it was about. A machine's private profile names its own pile and lists `friction` among its labels.

Fixing them is pile triage (openloops' `openloops-pile` skill): each item becomes an issue in the package that owns the fix, or is dropped with a reason. A tool that was refused or missing goes to the profile (a rule here, or the machine's private profile). A message that did not arrive goes to the tool behind `message_session`. Wording the conversation misunderstood goes to the instructions or the tool's `help`. A public repository gets the technical ask only, never the dictation.

## Agents

- `hatchway` skill: install and verify a connection for an outside agent on this machine (the steps, the checks, the Tailscale policy).
- `hatchway-muse` skill: when a task would be better handed to a personal Muse agent (Meta), which integration pattern fits, and the exact prompt to give it.

## `hatchway connector`: a profile on claude.ai from your own machine

```bash
hatchway connector --set-credentials                       # the OAuth app's client id and secret (secret read hidden)
hatchway connector --profile claude-ai-summaries --allow github:<login> --public-url https://<machine>.<tailnet>.ts.net
tailscale funnel --bg 8799                                 # public HTTPS; TLS ends on this machine
hatchway connector ... --check                             # prints the tunnel line, tests that the URL answers
hatchway connector ... --install                           # keep it running (launchd agent or systemd user unit)
```

It needs the `connector` extra (FastMCP 3 and `cryptography`). FastMCP's OAuth proxy (GitHub or Google; client registration, consent screen, tokens in an encrypted store) does the protocol; hatchway adds an allowlist of **exactly one identity**, checked on every request. Anyone else who signs in is refused and the refusal is written to `calls.jsonl`. The tunnel stays outside hatchway. The OAuth app is created once by hand (GitHub: Settings, Developer settings, OAuth Apps; callback URL `<public-url>/auth/callback`). `claude-ai-summaries` (also from bosun-fleet) is `claude-ai` without `session_turns` and `session_ledger`, the tools that quote a session's own words; a profile can take tools away from the one it extends with `drop = [...]`.
