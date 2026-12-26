> built 2026-12-26 03:59 UTC from 6c444d4 (main) · hatchway 0.0.126. Details: build_info.json

# index.html.md

# hatchway

A narrow, logged opening through which an outside agent reaches your tools.

```bash
pip install hatchway
hatchway authorize "ssh-ed25519 AAAA... my-agent" --agent assistant --from 100.101.102.103   # one confined key
hatchway check "crowsnest triage"                                     # what the gate would do
```

An agent that lives somewhere else (a personal assistant on its own cloud VM, another machine’s scheduler, a phone shortcut) gets one SSH key. That key can do exactly one thing: run `hatchway gate`, which reads the requested command line, checks it against a **profile** (an allowlist kept as a TOML file), logs the call, and runs the allowed command directly, never through a shell. Anything not in the profile is refused with a reason.

It is the “reach in” half of connecting an outside agent to the tools on your machine, with no new server, no open port and no new dependency: OpenSSH already has forced commands, and hatchway is the policy and the bookkeeping around one.

## What you get

- **An allowlist as data.** A rule names the words the agent sends, the command that actually runs (with fixed arguments the agent cannot remove, such as `--no-verify`), and exactly which flags and names it may add. Names are checked against a pattern and passed after `--`, so they can never be read as options. Shell characters are refused outright. A value flag given twice (`--note a --note b`) is refused: the target command might keep the first value, the last, or both, and the profile’s author checked only one. A flag without a value (`-q`) may repeat. A rule that carries the same flag name twice (two value flags sharing a name, or a name that is both a flag and a value flag) is refused when the profile loads, and `hatchway check-profile` reports it in a private profile (and exits 1); so are two rules of one file with the same `match` (only the first would ever decide a request) and a `match` that is not a non-empty list of non-empty words (an empty one would prefix every request). A key that its table does not know is refused too, naming the key and the table with the nearest known key (`require_flag` would otherwise leave a class with no gate, `rejects` a value flag without its refusals); each file is checked before `extends` merges it, so a refusal names the file it is in. `hatchway check`, `help` and the gate answer a refused profile in one line (the gate tells the agent only that the profile does not load, and logs why).
- **A confined key.** `hatchway authorize` writes one `authorized_keys` line with `command="hatchway gate --agent NAME"`, `restrict` (no shell, no port, agent or X11 forwarding, no pty), and `from=` set to what you pass as `--from`: the agent’s own address (what `tailscale ip -4` prints on its machine), so the key works from that one machine even if sshd is reachable elsewhere. `--from tailnet` admits every node of the tailnet (shared-in devices too) and `--anywhere` removes the restriction; both are warned about, and the command refuses to run without one of the three. `hatchway check-keys` lists the gate’s lines in `authorized_keys` that admit more than one machine. It keeps every other line, backs the file up first, and is idempotent. `hatchway revoke --agent NAME` takes it out.
- **A log of every call** in `~/.local/share/hatchway/calls.jsonl`: when, which agent, from where, what was asked, allowed or refused, exit status. Never the output. `hatchway log` shows the tail. `hatchway audit --out audit.html` renders it as one self-contained page a phone can read (no script, nothing loaded): who changed what and when, newest first and grouped by day, one row per allowed request of a class other than `read` (its start and end lines paired, a non-zero exit marked failed, a start with no end marked so); reads and refusals behind a checkbox; `--since 24h` or a date (default 7d), `--all` for the whole log. Every field is escaped and each unprintable character in it shown as `�`, the file is written mode 0600 as a new file, in folders made 0700 when it makes them (a symlink at `--out` is replaced, not followed), and only an identity this machine’s MCP server authenticated (the `auth=` part of the logged client) names who made a call: anything else, what a caller said about itself, is shown as an unchecked claim beside the word unattributed.
- **Gated classes.** A rule can belong to a class that stays off until a flag file exists. The bundled profile’s `dispatch` class (starting a Claude Code session) needs both `~/.config/hatchway/allow-dispatch` and a list of directories it may start sessions in.
- **A snapshot for pulling instead of waiting.** `hatchway snapshot` runs the profile’s snapshot requests (through the same allowlist) and writes the answers atomically to `~/.local/share/hatchway/out/`, with an `index.json` (each file mode 0600, each folder it makes 0700, whatever the umask). The agent reads them through the gate (`snapshot triage.md`) without waiting for anything to run. `hatchway schedule --every 300` keeps them fresh: as a [whenthen](https://github.com/thorwhalen/whenthen) job when whenthen is installed, else with launchd (macOS) or a systemd user timer (Linux). `hatchway schedule --status` says which, and its state.
- **Skills for the agents that set it up.** `hatchway install-skills` links the bundled skills into one or more Claude Code homes.

## The bundled profile: `claude-fleet`

For a machine running Claude Code sessions watched by [crowsnest](https://github.com/thorwhalen/crowsnest) (live sessions) and [openloops](https://github.com/thorwhalen/openloops) (what sessions left owed or blocked). `hatchway help` prints it, and it is what the agent gets when it sends `help`:

| Request                                                                                    | Runs                                                                                                                                                                                                              |
|--------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `crowsnest [--brief|--json]`                                                               | the roster across every configured Claude home                                                                                                                                                                    |
| `crowsnest triage [-q] [--json]`                                                           | what needs you, what is safe to close, what is working                                                                                                                                                            |
| `crowsnest show|turns|recap|brief NAME`                                                    | one session (show and turns quote its transcript)                                                                                                                                                                 |
| `crowsnest ledger [NAME...]`, `groups`, `synopsis GROUP`, `questions`, `lineage`, `report` | the rest of crowsnest’s read side                                                                                                                                                                                 |
| `ol`, `ol owed`, `ol blocked`, `ol dashboard`                                              | openloops; `owed` and `dashboard` always with `--no-verify` (verify predicates are commands taken from issue bodies, and a remote request never runs them); `blocked` runs no predicate, so it takes no such flag |
| `snapshot [FILE]`                                                                          | list or print the snapshot files                                                                                                                                                                                  |
| `crowsnest spawn NAME --cwd DIR --prompt TEXT`                                             | **gated**: starts a session on `sonnet`, in a directory under the dispatch roots                                                                                                                                  |

Nothing in it kills, reaps, messages or writes into a running session.

To change it for one machine, copy `hatchway/data/profiles/claude-fleet.toml` to `~/.config/hatchway/profiles/<name>.toml`, edit it, and set `profile = "<name>"` in `~/.config/hatchway/config.toml` (or pass `--profile <name>` to `authorize`, which puts it in that key’s forced command).

## The second transport: MCP

The same profile can be served as MCP tools, for an agent that speaks MCP but cannot open SSH (a claude.ai custom connector, so also the Claude app’s voice mode; Claude Desktop; another machine’s MCP client). One tool per rule: its `tool` name, its flags and names as typed parameters, its `help` as the description. Every call is turned back into the request words and goes through the gate, so it is decided, logged and locked exactly as an SSH call is.

**The caller may not be present.** A connector call can come from an autonomous client (a proactive agent app, a scheduled task) that runs with nobody watching, after reading mail and web pages anyone can write. So a call over MCP is not the same as “the account’s owner is asking”: a rule that writes (a `write` class, anything with a side effect) must not rely on the caller being present to notice or confirm, and should be reachable over MCP only when the profile’s own checks (a value pattern, a flag file, a lock) are enough on their own. Whether a given client honours a per-tool approval setting is that client’s business, not a lock this gate can count on.

Over MCP a class that is not `read` can be held back by a flag: `[classes.NAME] mcp = "flag"` refuses its tools until the file `allow-mcp-NAME` exists in the config folder (read at each call, so removing it switches the class off at once), `"off"` never serves it, `"on"` leaves it to the gate’s own checks, `"confirm"` asks a person at each call (below). A class that says nothing follows `[mcp] default` in `config.toml` (`on`, the long-standing behaviour, or `flag` to hold back every write class on that machine whose profile states no mode, until its flag exists; the bundled profiles state a mode for each write class, e.g. `taskdone`’s `task_report` is `on`). The bundled `dispatch` class, which starts an agent with your permissions, says `flag`: it needs `allow-mcp-dispatch` besides its own `allow-dispatch`. A profile that extends another can tighten a class’s `mcp` mode, never loosen one the base stated, and cannot move a rule into a freer class. This is *off by flag*, a standing switch that only a person on the machine can set; it is not a confirmation of each call, so a class with the flag present is open to an autonomous client. `mcp = "confirm"` is that per-call mode: the server asks an injected `confirmer(question) -> bool` (`mk_server(..., confirmer=...)`, a plain synchronous function: an async one is refused, so MCP elicitation needs a sync bridge, which hatchway does not supply) before each call, with the class and the whole call as the question (each word shell-quoted, printable only, a long value cut with the cut said; the text bound for stdin is shown only as a length; a call too long to show is refused, never cut). It fails closed: no confirmer wired, a `False` (or anything but `True`) or a confirmer that raises refuses the call, and no flag file stands in for the person. It sits between `on` and `flag` (a child profile may tighten `confirm` to `flag` or `off`, never loosen it to `on`), and the machine’s `[mcp] default` may be `confirm`. Which MCP clients honour elicitation is unverified, so hatchway wires no confirmer itself. The mode is enforced by the MCP server from its own copy of the profile: a raw SSH caller never meets it, as with `flag`. If the confirmer reaches out of the machine (a push service), the question goes with it. A call that comes through `hatchway mcp` (the local runner) is logged with `"via": "mcp"` and, when the MCP client identifies itself, a `"client"` field (the authenticated client id as `auth=`, what the client claims as `claimed=`, its user agent as `ua=`): data the client supplied, never a decision input. A call through `ssh_runner` carries neither by default, since the far gate sees only sshd’s environment; `ssh_runner(..., mark=True)` (`hatchway mcp --ssh HOST --mark`) leads the request with one marker word (`HATCHWAY-MARK:mcp:<client>:expect=<match>:class=<class>:mode=<mode>`, each part percent-encoded, at most 1024 characters) that the far gate strips before it decides anything. It logs the same `via`, and the label as `relayed_client`, never `client`: over SSH a label is what the caller *claims* (anyone holding the key can write `auth=...`), never an authenticated id. `expect` is the `match` of the rule the tool was built from, and it can only refuse: the far gate decides with its own profile, so a request it would decide with another rule is refused rather than run: a longer write rule that only the far profile has, under a served read rule, and equally a shorter, broader rule when the far profile lacks the tool’s own (profiles that drift apart refuse, they never run something else). A second part, `class=<name>`, is the class of that rule and works the same way: a far profile that files the same `match` under another class (whose MCP mode this server never applied, since only it enforces modes) refuses the request. A third part, `mode=<mode>`, is the MCP mode (`on`, `confirm`, `flag`, `off`) the tool serves the rule in: the far gate works out its own (its class’s `mcp`, else this machine’s `[mcp] default`; a `read` rule is always `on`) and refuses the request when it differs, so a far profile that keeps the class name but sets another `mcp` mode, or a machine whose default differs, is caught. The refusal never names the far mode. The local runner passes the same checks in `HATCHWAY_EXPECT`, `HATCHWAY_CLASS` and `HATCHWAY_MODE`. Without `--mark` the far gate checks none of this: over SSH the expected rule, class and mode travel only in the marker word, so an unmarked `ssh_runner` (the default) leaves the far gate to decide with its own profile alone, and a request its profile decides with another rule than the tool’s is run. Turn `--mark` on only once the far gate runs this release or later: a gate without the marker refuses every marked request, and one with the marker but older than `expect` logs the rule as part of the label, under `client` as before this release, and does not check it. A gate that knows `expect` but not `class` (or `class` but not `mode`) refuses every request that carries it, so update the far gate before the server. A gate behind sshd ignores the `HATCHWAY_*` environment variables the local runner sets (an `AcceptEnv` or a key’s `environment=` could pass them), and the local runner passes the gate no `SSH_*` variable.

```bash
pip install 'hatchway[mcp]'
hatchway mcp --profile claude-ai --list                    # the tools, with their signatures
hatchway mcp --profile claude-ai --http 8799 --no-auth     # serve on 127.0.0.1:8799/mcp, to any process on this machine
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

**How long a request may be.** The command line has at most 8,192 characters. A text a rule sends to standard input (`stdin = "--text"`) has its own maximum, 32,000 characters, and the whole request stays under 120,000 bytes, what one SSH command carries on Linux with room for the marker. A refusal says which of these it met, the maximum, and what to do instead.

The *runner* is the seam: `local_runner` runs the gate on this machine; `ssh_runner` sends the request to a key whose forced command is the gate, so a server process running as its own account reaches tools it holds no credentials for. `pinned_ssh_runner` is `ssh_runner` as a connector on a server should use it: the far host’s key checked against a pinned `known_hosts`, no prompt, a stalled far end dropped in about ten seconds, and an optional `port` for the reverse tunnel a machine keeps to the server. `routed_runner` sends a request to the runner of the longest leading words it matches (`"crowsnest"`, `"crowsnest intent"`); `with_fallback` asks a second machine only when the first cannot be reached; `fan_out` asks several machines in parallel and merges their answers, each line tagged with its machine, and names on its own line any machine that did not answer, so a partial list never reads as a whole one. Use it for reads only: a request that changes something goes to one runner. Two more combinators are for a request only one machine can carry out: `first_to_accept` (reads) asks every machine at once and answers with the first that accepts (exit 0), else names each machine and why; `probe_then_send` (writes) first asks every machine a read-only probe, sends the request only when exactly one said yes and every other was checked (it answered the command’s own “not here” status), and otherwise sends nothing and says which machines said what (it takes the server’s `profile` and the `classes` it offers, as `mk_tools` does, and refuses when built a probe rule of a class the server does not offer; it checks the probe before any machine is asked as a tool’s own call is checked: its words must be the probe rule’s, and the rule’s class served over MCP; a probe function that raises or gives no text is a refusal; with `ssh_runner(mark=True)` or a local runner each machine’s gate checks the probe’s rule, class and mode too). Both take the exit statuses that mean “not here” and “refused” as arguments, since they belong to the command. A rule with `withhold = true` keeps its arguments out of the gate’s log (search words, a conversation’s reference naming the person written to): the log keeps the rule’s words and the request’s length, and a refusal’s reason with the arguments masked. The MCP server’s own log says of a call it refuses which tool, which of the tool’s arguments and what kind of mistake, and of a message it cannot read only that. At DEBUG its libraries log arguments and answers: the server warns at start when they are at that level and a rule it serves has `withhold` or `stdin`. A rule’s `reply` (a template over `{out}`, the command’s output) shapes a successful answer for these transports, as `post_handoff` does to return a line to paste into Claude Code. Authentication is the job of whoever serves it on a network (`auth=` goes to `FastMCP`). Only the classes you name are offered (default: `read`). Long answers are paged: every tool takes `offset`, and the answer says where to resume. `tag=` (CLI `--tag`) is the name the client knows the connector by: every tool’s description starts with it and the instructions say to search for it, because a client holding many tools may offer some only through a tool search.

**A gateway may sit in front, never in place of the gate.** An MCP gateway (Cloudflare MCP server portals, agentgateway, Kong AI Gateway, MetaMCP) can put identity and per-user tool sets in front of `hatchway mcp --http`, with no change here. It decides which whole tools a caller may use; the gate decides the argv (fixed arguments, a pattern on each name, no shell, a flag file for a gated class) and still has to run behind it.

**The `claude-ai` profile** is no longer bundled: it ships in the product package `bosun-fleet`, which registers its profile directory through the `hatchway.profiles` entry point, so `--profile claude-ai` resolves by name once that package is installed. It is shaped for a conversation, typed or spoken, and extends the bundled `chantey` and `beaconry` fragments. A machine adds what only it has in a private profile that starts with `extends = "claude-ai"`; any package can contribute profiles the same way.

**Bundled fragments** (extended by a product profile, never served alone) and the classes they add:

| Fragment   | Class                                                | What it offers                                                                                                                                                                                                                                                                                                               |
|------------|------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `beaconry` | `read`, `alerts_write`                               | the monitoring notice history; acknowledge and silence (reversible, audited)                                                                                                                                                                                                                                                 |
| `chantey`  | `listen`                                             | steer the media player                                                                                                                                                                                                                                                                                                       |
| `taskdone` | `task_report` (gated: flag file `allow-task-report`) | `task_done`: report a manual task’s outcome (`done`, `blocked`, `needs-owner`; a capped note with the last two) through `ol done --by browser`. It reports and closes nothing itself: the task’s own check decides, on the machine that runs checks. A machine narrows the task id to its own repositories with `[[narrow]]` |

**The bundled `listening` profile** is a connector for steering a media player and nothing else: the nine `audio_` tools (`audio_list`, `audio_play`, `audio_pause`, `audio_resume`, `audio_next`, `audio_previous`, `audio_seek`, `audio_set_speed`, `audio_status`), through the machine’s `chantey` command. Its rules live in the shared `chantey` fragment, which a product profile such as `claude-ai` can extend too, so they are said once. A profile may name the classes a bare connector offers (`serve = ["read", "listen"]`); `hatchway mcp --profile listening` therefore offers all nine, and `--classes` still overrides. It serves one account: the player’s data is that account’s.

## Configuration

`~/.config/hatchway/config.toml`, every key optional:

```toml
profile = "claude-fleet"
path = ["~/.local/bin"]           # where the commands live (sshd's PATH is minimal)
timeout = 120                     # seconds before a command is stopped (1 to 86400, a day)
busy_wait = 30                    # seconds a concurrent call queues before it is answered busy (0 to 300)
busy_queue = 4                    # calls per agent that may wait at once
[roots]                           # extra directories file rules may serve, by name
[dispatch]
roots = ["~/projects"]            # where a gated spawn may start a session
[snapshot]
to = ""                           # optional private copy: a local dir or host:path
```

## Reading folders: the `tree` rule kind

A rule of kind `tree` lets the agent list a folder or read a text file anywhere under folders this machine names, read-only, and nowhere else. The rule says only what it does; the folders, a deny list and the caps are the machine’s, in its `config.toml`:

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

With no `[trees.NAME]` table every tree rule is refused. A path is refused when it contains `..`; when the path as asked or the path it resolves to lies outside every root (so a symlink that leads out is refused, whatever it is called); when either has a hidden part (`.env`, `.git`, `.ssh`) or a name on the built-in floor (keys and certificates, `id_*`, `*secret*`, `*credential*`, `*password*`, token files, `*.env`); and when the config’s own `deny` names it (a name glob, a path glob below a root, or an absolute folder). The config can add to the floor, never remove from it. The file is then opened one part at a time with `O_NOFOLLOW`, so a folder swapped for a symlink after the check is refused, not followed; only a regular text file is read (no FIFO, device or binary). A listing never follows a link and leaves out hidden and refused entries, saying how many. Every call is logged like any other.

## Gates and `extends`

A profile that extends another can add a gate (`requires_flag`) to an ungated class, never drop one, and never rename one: a gate’s name is fixed by the base, so the base’s flag file keeps unlocking the class. Restating the same name is fine; a different one is refused at load.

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

Only patterns may be narrowed (a rule’s positional pattern and its value flags’ patterns); `argv`, flags and class are inherited. A narrowing is kept as one more pattern beside the rule’s own (a value must fullmatch every one), so it can only remove what the rule allowed, whatever the new pattern says, and the “did you mean” hint still reads the rule’s names. A `[[narrow]]` that names no rule, carries anything but patterns, or holds a pattern that is not a valid expression is refused when the profile loads. Narrowing keeps a fix to the bundled rule reaching the machine; it does not stop the same profile from replacing a rule with `[[rule]]`. `hatchway check-profile` lists each `[[narrow]]` as an informational finding. A `[[narrow]]`’s `tool` and each `drop = [...]` name are the names the MCP server shows (a rule’s `tool`, else its words joined by `_`, every other character but letters, digits and `_` also becoming `_`). A `drop` is refused when the profile loads if it names no tool of the profile it extends, if a `[[rule]]` of the profile serves the dropped match again under another name, or if the profile has no `extends`: a name that names no tool never loads with the tool it meant to take away still served. A rule restated under the same name, or a new rule that takes the dropped name, replaces it as written. What a profile changes of what it extends (a rule it drops, narrows or restates) is carried up through every profile that extends it: a profile that extends a list of bases, in which another base serves such a rule in another form (as it was before the change, say, or even narrower: any difference counts), is refused when it loads until it drops the rule again or restates it with `[[rule]]` (a `[[narrow]]` is not enough), so a list cannot undo a drop, a narrow or a restatement. Rules are compared as written. Bases that merely override each other on a rule neither of them changed still merge in order. A `drop` removes a rule, not a request: a wider rule of the profile’s own can still allow what the dropped rule did, and `hatchway check-profile` says so (`drop-still-allowed`) when another rule still allows one of the dropped rule’s forms: its bare words, its required words, then each flag, each value flag with a value its pattern takes, and one more positional. Only forms the dropped rule itself allowed are reported, and a value comes from a few placeholders or a pattern’s own plain choice (`open|closed`, `(?:open|closed)`), so not every value a pattern takes is tried; a dropped file or tree rule is tried by its bare words only, since its forms depend on this machine’s roots and trees. Likewise a `[[narrow]]` narrows one rule, not a request: since the longest match decides, only a rule whose match extends the narrowed rule’s can serve a request it refuses (`git checkout release` as its own rule, with `git checkout` narrowed to `main`). `check-profile` puts each form of each such rule to the narrowed rule, before any narrow (its own patterns kept) and after, as the gate reads it (a required flag, or the flag a rule reads as stdin, counts as given on both sides when the form lacks it), and reports a narrow that refuses what the longer rule serves (`narrow-still-allowed`, one finding per narrowed rule, naming the longer rules). It tries the same forms as for a drop, so a value the longer rule takes beyond them is not tried, and only exec rules, both the narrowed one and the longer ones: a file or tree rule’s answer depends on this machine’s roots and trees.

## A reverse tunnel for a machine nobody can reach

A laptop behind NAT, or a server that is not on your tailnet, can still serve the gate to a server’s MCP transport: `hatchway tunnel --to SERVER --port 2222` writes and loads a launchd agent (macOS) or a systemd user unit (Linux) that keeps `ssh -N -R 127.0.0.1:2222:127.0.0.1:22 SERVER` up (restarted after 30 s if it drops; on Linux it runs while you are logged in, so run `loginctl enable-linger $USER` to keep it after logout, and run `ssh SERVER true` once by hand first: the job is non-interactive, so an unknown host key or a passphrase-locked key makes it fail silently every 30 s). `--status` says whether the job is installed here, whether the far end is listening on the server (`nc` there, else its socket list; `null` means it could not tell; the probe runs as `sh -c`, so a csh or tcsh login shell is fine, and a login banner is not read as a socket list or as `nc`’s answer: the probe’s marks carry a token made for that one run; the probe opens no port forward and no shared master of its own), where it is bound (`bound`, from `ss` or `netstat` on the server) and whether that reaches beyond loopback (`exposed`); it reads the ssh configuration again (`config_forwards`, `config_error`), since the job re-reads it on each restart, and exits 1 when the far end is down, exposed, or listening where the binding could not be read, or when the configuration now adds forwards. The install (once it has loaded a job; on a reinstall, the old job’s forward too) and `--remove` (with the ssh written in the job, when it still exists) also ask an old shared master connection to drop this tunnel’s forward (`ssh -O cancel`, result ignored), which a job installed before `ControlPath=none` may have left holding the server’s port (as root, with a `ControlPath` in a shared folder such as `/tmp` that has no `%u` in it, that cancel can also drop another local account’s identical forward: give your ssh configuration a per-user `ControlPath`, or run the tunnel as a normal user). `--remove` stops it and deletes its files; `--dry-run` prints the files and changes nothing, after the same checks the install makes (`ssh -G`, which `--status` also runs, executes any `Match exec` command in your configuration). The install refuses an ssh host entry that adds its own forwards, or sets `ClearAllForwardings yes`, `Tunnel` or `ForkAfterAuthentication yes`, and one `ssh -G` cannot read (an ssh before OpenSSH 6.8 or Dropbear has no `-G`; read with the ssh the job runs and its options; the job never shares a master connection): use another alias, or `user@host`. `--status`, `--remove` and a reinstall run the ssh written in the job only for one plain user in their own home (real, effective and saved user ids equal and not root, and the same for group ids; `HOME` that user’s home), and only from a regular file; a systemd unit counts only when its text is exactly what hatchway writes for the ssh it names, no unit of the same name exists in any user unit folder, and no drop-in folder of its own name or a dash prefix of it exists in any user unit folder; the type-level `service.d`, which a distribution may ship for every service, counts only when one of its `*.conf` sets more than time limits, restart and stop settings and resource limits (`ExecStart`, a bind mount, a root folder, an environment…), or cannot be read to tell. hatchway does not try to read a unit the way systemd does (nor the manager’s own settings, such as `environment.d` or `DefaultEnvironment=`), and reads the unit folders (`XDG_CONFIG_DIRS`, `XDG_DATA_DIRS` and the rest) from its own environment, not from the user manager’s; the install refuses an ssh whose path is not absolute or not normalized (`..`, `.`, `//`) or has a control character or a byte that is not UTF-8, and, with systemd, which reads the path itself, one with a `$`, backslash, quote or (for margin) a glob character (launchd runs the path as written, so on macOS those are fine). With no ssh given, it uses the ssh on `PATH`, or `/usr/bin/ssh` when `PATH` gives a relative one; as root, or under `sudo -u` with someone else’s `HOME`, they use the ssh on `PATH`. As root, the install, `--remove` and `hatchway schedule` refuse to write or delete a job file in a folder another user owns or can redirect (`sudo` without `-H` keeps your `HOME`): use `sudo -H`, or run it as that user. That check trusts the owner and mode bits each folder reports: an access control list that lets another user write a folder (macOS `chmod +a`), or a FUSE mount with `allow_other` that reports root as owner, is not seen.

**As root**, every command that writes or runs something (`setup`, `schedule`, `snapshot`, `authorize`, `revoke`, `install-skills`, `profile`, `tunnel`, `mcp`, `connector`, `audit`; not the gate, whose environment comes from sshd) first refuses an environment that may be another user’s: `HOME` must be root’s home exactly as written (`sudo` without `-H` keeps yours; a link to it is refused too), and no variable may move a folder hatchway or whenthen uses (`HATCHWAY_*` or `WHENTHEN_*` ending in `DIR`, `HOME`, `PATH` or `FILE`) or shape the interpreter (any `PYTHON*` variable but a few harmless ones such as `PYTHONUNBUFFERED`, `PYTHONIOENCODING` and `PYTHONDONTWRITEBYTECODE`: `PYTHONPATH`, `PYTHONHOME`, `PYTHONPYCACHEPREFIX`, `PYTHONWARNINGS` and the like). The refusal stops what would follow, not what already ran: Python has started with those variables and imported its standard library through them before hatchway can look, so the real defence is an environment reset before Python starts (`sudo` without `-E`, or `su -`). It then drops the rest of the caller’s environment (`su` without `-` keeps that user’s `PATH`, `XDG_*` and `CLAUDE_CONFIG_DIR`) and runs with root’s own: root’s `HOME`, a `PATH` of the folder of hatchway’s interpreter, root’s `~/.local/bin` and the system folders, `XDG_RUNTIME_DIR=/run/user/0` when it exists, a fixed locale, and only these from the caller: whenthen’s task variables, `HATCHWAY_TZ`, the connector’s `HATCHWAY_OAUTH_CLIENT_ID` and `_SECRET`, `SSH_AUTH_SOCK` when the agent is root’s own (the socket and its folder root’s, the folder writable by no one else: root’s ssh would add root’s key to another user’s agent), `TERM` and the proxy variables. The interpreter’s folder leads `PATH` only when root alone can write it and every folder above it. So the config’s tool folders, the commands the snapshot runs, `systemctl` and the job whenthen saves all see root’s; a tool found only on your own `PATH` is not found (install it for root, or run as that user). Use `sudo -H` or `su -`: `su` without `-` stays unsafe for anything run as root, hatchway or not. A dry run of the schedule writes nothing, not even whenthen’s intent, and says when the stored intent differs from the bundled one (its command, phrases, description or parameters).

**The Python root runs** must be root’s too: as root, hatchway refuses to schedule or to serve when another user can change anything its interpreter imports (a checkout an editable install or a `.pth` file names, a linked folder, a `site-packages` not made yet), and names it. An MCP server that runs as root asks again at each call, which costs one look at each file while nothing has moved, and the full check once something has; after an install into its environment, start it again. To see what would be refused on a machine, as root: `cd / && python -P -c "from hatchway.install import refuse_foreign_python; refuse_foreign_python()"` with hatchway’s own interpreter (`-P`: without it, the folder you stand in counts as imported from, and is walked). Silence is a pass. A command that needs code another user can change does not belong in that interpreter: a rule’s `argv` is a program of its own, so install it in an environment of its own, in a folder of the config’s `path`, and let it run a copy only root can change, or as that other user.

Security: the tunnel asks the server to bind loopback only, which the server honours unless its `sshd_config` has `GatewayPorts yes` (`sshd -T | grep -i gatewayports` shows it; `--status` reports it as `exposed`), but anyone who can log in on the server can open that port, and it reaches this machine’s whole sshd, not only the gate: what protects you is the confined key (`restrict`, the forced command), not the port, and no other key or password login should work for that account. `from=127.0.0.1,::1` limits the key to connections that start on this machine, which is where a tunnelled connection comes from. Authorise the key for the tunnel’s source address, which is loopback on the server: `hatchway authorize KEY --agent NAME --from 127.0.0.1,::1`. Do not enable `GatewayPorts` on the server.

## Changing a private profile

`hatchway profile apply PATCH.toml --expect-allowed allowed.txt --expect-refused refused.txt [--flag NAME]` merges a file of `[[rule]]` (and `[classes.NAME]`) tables into this machine’s private profile, replacing a rule by its `match` exactly as `extends` does, then decides every request in the two files (one per line) and compares. It is a dry run, computed in a scratch copy of the config folder, unless you add `--apply`; an apply backs the profile up first and puts it back, and removes a flag it created, when any answer is wrong. `--flag NAME` creates the flag file `allow-NAME` that a gated class needs. The exit status is 0 when every expectation held, 1 when one did not, 2 when the patch cannot be merged. A reviewer reads the patch and the two request files, not a script.

## The security model, in one paragraph

What the key can do is the profile, so read it before you authorise a key. Read commands still send what they read to wherever the agent runs: `crowsnest show` quotes your sessions’ transcripts, so authorise only an agent you would show them to. Keep the `from=` restriction. If the agent joins your Tailscale tailnet, give it a policy that allows **only TCP port 22** to the machines it serves and **no Tailscale SSH rule**: Tailscale SSH authenticates by tailnet identity and never reads `authorized_keys`, so it would bypass the gate entirely. `100.64.0.0/10` is also ordinary carrier-grade NAT space, so pass the agent’s own tailnet address as `--from` (`--from 100.x.y.z`; `--from tailnet` is the whole range and `check-keys` warns about it). Leave dispatch off until you have watched the log for a while: a session it starts runs code as you. The bundled rule pins `--model sonnet` and `--permission-mode default` (the session asks before acting), refuses a prompt that starts with `-`, and starts sessions only under the directories you list.

Also built in: the commands run with an allowlisted environment (nothing the connecting client can set reaches them beyond `LANG`), in their own process group so a timeout (`timeout`) stops their children too, a command’s own exit status passed on, one call at a time per agent (a concurrent call queues for up to `busy_wait` seconds, 30 by default, up to 300, and is then refused with exit 75; at most `busy_queue` calls per agent wait at once, 4 by default, and one more is refused at once; the wait is logged as `waited`, and an allowed call’s `seconds` includes it), and every allowed call is logged before it runs, so a dropped connection still leaves its line. One exit status is changed: a command that ends with 255, or by a hangup signal, is answered 254 (the log keeps its own status), because 255 is `ssh`’s own. It means `ssh` could not connect or lost the connection, and in the second case the command may have run.

A rule that publishes text through `correspond send` (an issue, a comment) belongs with `--require-check` in its `argv`: without it `correspond send` falls back to a no-op publication check when the host’s config names none. The flag needs correspond 0.0.57 or later; an older correspond rejects the unknown flag, so the rule fails closed rather than skipping the check. (The `claude-ai` profile’s `create_issue` and `comment_issue` rules already carry it.)

## Friction from a conversation

When something in a claude.ai conversation is awkward, slow, wrong or refused, the owner says so (“that’s annoying”, “note that friction”) and the conversation files it where fixes are picked up, instead of it being forgotten when the call ends. The `claude-ai` profile’s instructions send it to a capture pile: `pile_capture` with the label `friction`, the owner’s words, then one line naming the tool or answer it was about. A machine’s private profile names its own pile and lists `friction` among its labels.

Fixing them is pile triage (openloops’ `openloops-pile` skill): each item becomes an issue in the package that owns the fix, or is dropped with a reason. A tool that was refused or missing goes to the profile (a rule here, or the machine’s private profile). A message that did not arrive goes to the tool behind `message_session`. Wording the conversation misunderstood goes to the instructions or the tool’s `help`. A public repository gets the technical ask only, never the dictation.

## Agents

- `hatchway` skill: install and verify a connection for an outside agent on this machine (the steps, the checks, the Tailscale policy).
- `hatchway-muse` skill: when a task would be better handed to a personal Muse agent (Meta), which integration pattern fits, and the exact prompt to give it.

## `hatchway connector`: a profile on claude.ai from your own machine

```bash
hatchway connector --set-credentials                       # the OAuth app's client id and secret (secret read hidden)
hatchway connector --profile claude-ai-summaries --allow github:<login> --public-url https://<machine>.<tailnet>.ts.net
tailscale funnel --bg 8799                                 # public HTTPS; TLS ends on this machine
hatchway connector ... --check                             # prints the tunnel line, tests that the URL answers
hatchway connector ... --install                           # keep it running (launchd agent or systemd user unit); again: restart it as told now
```

It needs the `connector` extra (FastMCP 3 and `cryptography`). FastMCP’s OAuth proxy (GitHub or Google; client registration, consent screen, tokens in an encrypted store) does the protocol; hatchway adds an allowlist of **exactly one identity**, checked on every request. Anyone else who signs in is refused and the refusal is written to `calls.jsonl`. The tunnel stays outside hatchway. The OAuth app is created once by hand (GitHub: Settings, Developer settings, OAuth Apps; callback URL `<public-url>/auth/callback`). `claude-ai-summaries` (also from bosun-fleet) is `claude-ai` without `session_turns` and `session_ledger`, the tools that quote a session’s own words; a profile can take tools away from the one it extends with `drop = [...]`.


# api.html.md

# API reference

| [`hatchway`](_autosummary/hatchway.html.md#module-hatchway)   | hatchway: a narrow, logged opening through which an outside agent reaches your tools.   |
|-----------------------------------------------------------------------------|-----------------------------------------------------------------------------------------|


# _autosummary/hatchway.html.md

# hatchway

hatchway: a narrow, logged opening through which an outside agent reaches your tools.

An agent that lives elsewhere (a personal assistant on its own cloud VM, a phone
shortcut, another machine’s scheduler) gets one SSH key. That key can do one thing:
run [`gate()`](_autosummary/hatchway.html.md#hatchway.gate), which reads the requested command line, checks it against a profile
(an allowlist kept as data), logs it, and runs it without a shell, or refuses.

```pycon
>>> from hatchway import decide, load_profile
>>> profile = load_profile("claude-fleet")
>>> decide("crowsnest triage --quiet", profile).allowed
True
>>> decide("crowsnest spawn x --prompt hi", profile).allowed   # gated off by default
False
```

### Functions

| [`authorize`](_autosummary/hatchway.html.md#hatchway.authorize)(public_key, \*, agent[, profile, ...])   | Add (or confirm) the gate's line for `public_key`, keeping every other line.                        |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------|
| [`decide`](_autosummary/hatchway.html.md#hatchway.decide)(request, profile, \*[, flags_present, ...]) | Decide what to do with `request` (the agent's command line, as SSH hands it).                       |
| [`describe`](_autosummary/hatchway.html.md#hatchway.describe)(profile)                                  | One line per rule, for the `help` answer an agent gets.                                             |
| [`gate`](_autosummary/hatchway.html.md#hatchway.gate)([request, agent, profile, settings])          | Decide and run one request.                                                                         |
| [`install_schedule`](_autosummary/hatchway.html.md#hatchway.install_schedule)(\*[, every, dry_run, ...])        | Run the snapshot every `every` seconds.                                                             |
| [`install_skills`](_autosummary/hatchway.html.md#hatchway.install_skills)(\*[, homes, force, dry_run])        | Link the bundled skills (and agents, if any) into each Claude home.                                 |
| [`key_line`](_autosummary/hatchway.html.md#hatchway.key_line)(public_key, \*, agent[, profile, ...])    | The `authorized_keys` line that confines `public_key` to the gate.                                  |
| [`load_profile`](_autosummary/hatchway.html.md#hatchway.load_profile)([name_or_path, settings, check])      | The profile, with `extends` resolved.                                                               |
| [`load_settings`](_autosummary/hatchway.html.md#hatchway.load_settings)(\*[, config_file])                   | Read `config.toml` (absent is fine) into [`Settings`](_autosummary/hatchway.html.md#hatchway.Settings). |
| [`revoke`](_autosummary/hatchway.html.md#hatchway.revoke)(agent, \*[, authorized_keys, dry_run, ...]) | Remove every line whose forced command is the gate for `agent`.                                     |
| [`snapshot`](_autosummary/hatchway.html.md#hatchway.snapshot)(\*[, profile, settings])                  | Run every snapshot request once; return the index that was written.                                 |

### Classes

| [`Decision`](_autosummary/hatchway.html.md#hatchway.Decision)(allowed, request[, reason, rule, ...])   | What the gate does with a request: run `argv`, print `path`, or refuse.   |
|----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`Profile`](_autosummary/hatchway.html.md#hatchway.Profile)(rules[, classes, name, snapshot, ...])    | A named set of rules plus the gating of their classes.                    |
| [`Rule`](_autosummary/hatchway.html.md#hatchway.Rule)(match[, argv, kind, klass, flags, ...])      | One allowed command shape.                                                |
| [`Settings`](_autosummary/hatchway.html.md#hatchway.Settings)([profile, path, timeout, ...])           | The resolved configuration the gate and the snapshot run with.            |

### *class* hatchway.Decision(allowed, request, reason='', rule=None, argv=(), path='', stdin=None, located=None, quotes=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What the gate does with a request: run `argv`, print `path`, or refuse.

#### located *: [object](https://docs.python.org/3/builtins/functions.html#object)* *= None*

a `tree` rule’s checked path (`tree.Located`), carried to the gate that opens it

#### quotes *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

not for the log of a rule
whose words may be private

* **Type:**
  a refusal whose `reason` quotes a word of the request

### *class* hatchway.Profile(rules, classes=dict(), name='', snapshot=(), instructions='', serve=(), warnings=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A named set of rules plus the gating of their classes.

#### rule_for(tokens)

The rule with the longest `match` that prefixes `tokens`.

* **Return type:**
  [`Rule`](_autosummary/hatchway.policy.html.md#hatchway.policy.Rule) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### serve *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

the classes a connector over this profile offers when the caller names none (empty:
reading only). A profile made for one purpose (`listening`) says so here.

#### warnings *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

what [`hatchway.check.check_profile()`](_autosummary/hatchway.check.html.md#hatchway.check.check_profile) found when the profile was loaded with
`check=True` (one line each); empty otherwise. Never consulted by a decision.

### *class* hatchway.Rule(match, argv=(), kind='exec', klass='read', flags=frozenset({}), value_flags=(), max_positional=0, min_positional=0, positional_pattern='[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}', root='', help='', tool='', arg='', param='', stdin='', reply='', tail=(), positional_also=(), tree='', action='', withhold=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One allowed command shape.

`kind` is `exec` (run `argv` plus the checked extras), `file` (print one
file, named by the single positional argument, from the directory `root`) or `tree`
(`action` `list` or `read`: a folder or a text file anywhere under the folders the
machine’s config names for the tree `tree`; see [`hatchway.tree`](_autosummary/hatchway.tree.html.md#module-hatchway.tree)).
`klass` groups rules for gating: a class listed in the profile’s `[classes]`
table with `requires_flag` is refused until that flag file exists.

`tool`, `param` and `arg` only name things for other transports (the MCP
tool’s name, its positional parameter’s name and that parameter’s description); `stdin` names a `free` value flag
whose value is written to the command’s standard input instead of its arguments,
so a body of text (a note to publish) never lands in `argv`. `reply` shapes a
successful answer for those transports: a template whose only field is `{out}`, the
command’s output stripped (a published link turned into a line to paste elsewhere).
`tail` is fixed words placed after the request’s arguments (`-`, for a command
that reads its text from standard input only in that position). `withhold` keeps the
request’s arguments out of the gate’s log (the rule’s words and the arguments’ length
are logged instead), for arguments that are themselves personal data: search words, a
conversation’s reference naming the person written to.

#### positional_also *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

an argument must fullmatch every one too

* **Type:**
  narrowings of `positional_pattern` (`[[narrow]]`)

#### tree *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

the configured tree (`[trees.NAME]`) and `list` or `read`

* **Type:**
  a `tree` rule

### *class* hatchway.Settings(profile='claude-fleet', path=list(), timeout=120, busy_wait=30, busy_queue=4, roots=dict(), dispatch_roots=list(), trees=dict(), snapshot_to='', mcp_default='on', config_dir=config_dir(), data_dir=data_dir())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The resolved configuration the gate and the snapshot run with.

#### all_roots()

File-rule roots: `out` (the snapshot) always, plus the configured ones.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### mcp_default *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'on'*

how a class that does not say `mcp` is reached over MCP (`config.toml` `[mcp] default`):
`on` (the long-standing behaviour) or `flag` (needs `allow-mcp-NAME`)

#### served_trees()

The configured trees, each also refusing the gate’s own config and records.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)]

#### trees *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Tree](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)]*

the folders each tree rule may read, parsed (a bad table raises)

* **Type:**
  `[trees.NAME]`

### hatchway.authorize(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', authorized_keys='~/.ssh/authorized_keys', replace=False, dry_run=False, settings=None)

Add (or confirm) the gate’s line for `public_key`, keeping every other line.

Returns `{"action": "added" | "ok" | "replaced" | "conflict", ...}`, plus
`"warnings"` when `from_` admits more than one machine (see `from_warning()`).
A line for the same key with different options is a `conflict` unless `replace`.
The command line asks for `--from` (an address, or `tailnet`) or `--anywhere`
rather than defaulting; this function keeps the tailnet range as its default.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.decide(request, profile, `*`, flags_present=frozenset({}), dispatch_roots=(), roots=None, trees=None, expect=(), expect_class='', expect_mode='', mcp_default='on')

Decide what to do with `request` (the agent’s command line, as SSH hands it).

`flags_present` names the flag files that exist (a gated class needs its flag);
`dispatch_roots` are the directories a `path_under_roots` value must sit in;
`roots` maps a file rule’s `root` name to a directory; `trees` maps a tree rule’s
`tree` name to its configured [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree) (none: every tree rule is
refused).

`expect` (a rule’s `match`, sent by an MCP server with the request) refuses a request
this profile decides with any other rule, longer or shorter: a tool built from one
machine’s copy of a rule cannot reach a longer rule only the deciding machine’s profile
has, nor run under a broader rule when that profile lacks the tool’s own. It can only
refuse; left empty, nothing changes.

`expect_mode` (the mode the tool serves that rule in, `effective_mcp_mode()` of the tool’s
machine) refuses a request whose rule this profile reaches over MCP in another mode, with
`mcp_default` (this machine’s `[mcp] default`) standing for a class that says nothing.

`expect_class` (the class of that rule, sent the same way) refuses a request this profile
decides with the same `match` under another class: an MCP mode (`flag`, `confirm`,
`off`) is enforced only from the server’s own copy of the profile, so a far profile
that files the rule under a different class (say a stricter one, whose mode the server
never applied) must not serve it. It compares class names, not modes.

```pycon
>>> q = Profile.from_dict({"rule": [{"match": ["gh", "issue"], "argv": ["gh", "issue"]},
...     {"match": ["gh", "issue", "close"], "argv": ["gh", "issue", "close"]}]})
>>> decide("gh issue close 5", q, expect=["gh", "issue"]).reason
"this machine decides the request with another rule than the tool's 'gh issue'"
```

```pycon
>>> p = Profile.from_dict({"rule": [
...     {"match": ["snapshot"], "kind": "file", "root": "out"}]})
>>> decide("snapshot ../../.ssh/id_ed25519", p, roots={"out": "/tmp/o"}).allowed
False
```

* **Return type:**
  [`Decision`](_autosummary/hatchway.policy.html.md#hatchway.policy.Decision)

### hatchway.describe(profile)

One line per rule, for the `help` answer an agent gets.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.gate(request=None, `*`, agent='agent', profile=None, settings=None)

Decide and run one request. `request` defaults to `$SSH_ORIGINAL_COMMAND`.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### hatchway.install_schedule(\*, every=300, dry_run=False, use_whenthen=None, source='hatchway schedule', quote='', home=None, platform=None, run=<function run>, which=<function which>)

Run the snapshot every `every` seconds.

Through whenthen when it is there (`use_whenthen=None` decides; an interval under a
minute cannot be a whenthen job), else with launchd (macOS) or a systemd user timer.
`home`, `platform`, `run` and `which` are the seams a test replaces (see
[`hatchway.jobs.load_user_job()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.load_user_job)).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install_skills(`*`, homes=None, force=False, dry_run=False)

Link the bundled skills (and agents, if any) into each Claude home. Idempotent;
something else already at a name is reported as `conflict` and left alone.
Rows are those of `hatchway._bundled.install_bundled()`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.key_line(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', binary=None)

The `authorized_keys` line that confines `public_key` to the gate.

```pycon
>>> key_line("ssh-ed25519 AAAAC3Nz hatch", agent="muse", binary="/b/hatchway")
'command="/b/hatchway gate --agent muse",restrict,from="100.64.0.0/10,fd7a:115c:a1e0::/48" ssh-ed25519 AAAAC3Nz hatch'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.load_profile(name_or_path='claude-fleet', `*`, settings=None, check=False)

The profile, with `extends` resolved.

`check=True` also fills [`Profile.warnings`](_autosummary/hatchway.html.md#hatchway.Profile.warnings) with what
[`hatchway.check.check_profile()`](_autosummary/hatchway.check.html.md#hatchway.check.check_profile) finds (a rule redefined from a bundled one, a class
dropped, or a refusal at load, which loads the profile a second time). It is for
long-lived callers that can say so (the MCP server, `setup`), not the gate, which is
a new process per request and must not pay for it or print it.

* **Return type:**
  [`Profile`](_autosummary/hatchway.policy.html.md#hatchway.policy.Profile)

### hatchway.load_settings(`*`, config_file=None, \*\*overrides)

Read `config.toml` (absent is fine) into [`Settings`](_autosummary/hatchway.html.md#hatchway.Settings).

* **Return type:**
  [`Settings`](_autosummary/hatchway.config.html.md#hatchway.config.Settings)

### hatchway.revoke(agent, `*`, authorized_keys='~/.ssh/authorized_keys', dry_run=False, settings=None)

Remove every line whose forced command is the gate for `agent`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.snapshot(`*`, profile=None, settings=None)

Run every snapshot request once; return the index that was written.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### Modules

| [`apply`](_autosummary/hatchway.apply.html.md#module-hatchway.apply)         | Change a machine's private profile and prove the change, or put it back.                             |
|--------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------|
| [`audit`](_autosummary/hatchway.audit.html.md#module-hatchway.audit)         | An attributed audit page from the gate's `calls.jsonl`: who changed what, and when.                  |
| [`check`](_autosummary/hatchway.check.html.md#module-hatchway.check)         | Check a private profile against the rules it shadows.                                                |
| [`clock`](_autosummary/hatchway.clock.html.md#module-hatchway.clock)         | Times in an answer, in the reader's own zone, with the zone named.                                   |
| [`config`](_autosummary/hatchway.config.html.md#module-hatchway.config)       | Where hatchway keeps its configuration and its records, and how a profile is found.                  |
| [`connector`](_autosummary/hatchway.connector.html.md#module-hatchway.connector) | Serve a profile to claude.ai from your own machine: OAuth for exactly one identity, behind a tunnel. |
| [`install`](_autosummary/hatchway.install.html.md#module-hatchway.install)     | Putting a hatch on a machine: the `authorized_keys` line, the snapshot timer, the skills.            |
| [`jobs`](_autosummary/hatchway.jobs.html.md#module-hatchway.jobs)           | Write a per-user launchd agent or systemd user unit and load it: the one place that does.            |
| [`mcp`](_autosummary/hatchway.mcp.html.md#module-hatchway.mcp)             | The second transport: a profile served as MCP tools, one tool per rule.                              |
| [`policy`](_autosummary/hatchway.policy.html.md#module-hatchway.policy)       | The allowlist: which command lines an outside agent may run, decided without running anything.       |
| [`tree`](_autosummary/hatchway.tree.html.md#module-hatchway.tree)           | Read-only access to allowlisted folder trees: the `tree` rule kind.                                  |
| [`tunnel`](_autosummary/hatchway.tunnel.html.md#module-hatchway.tunnel)       | Keep a reverse tunnel up, so a server can reach this machine's gate through loopback.                |


# _autosummary/hatchway.apply.html.md

# hatchway.apply

Change a machine’s private profile and prove the change, or put it back.

`hatchway profile apply PATCH.toml --expect-allowed FILE --expect-refused FILE` does what
the owner’s two one-off scripts did, once: read the machine’s private profile, replace the
rules the patch names (by `match`, exactly as `extends` merges them), create a flag file
if asked, then decide every expected request and compare. It is a dry run unless told to
apply: the dry run builds the result in a scratch copy of the config folder, so nothing real
changes. An apply backs the profile up first and restores it (and removes a flag it created)
when any expectation fails, then says which.

`--flag NAME` creates the flag file `allow-NAME` (a gated class’s `requires_flag`) when applying.

A patch is a profile fragment: `[[rule]]` tables, and `[classes.NAME]` tables, nothing
else. Its text is kept as written, so a reviewer reads the file that is applied.

### Functions

| [`apply_patch`](_autosummary/hatchway.apply.html.md#hatchway.apply.apply_patch)(patch, \*[, expect_allowed, ...])   | Merge `patch` into the private profile `profile` (default: the configured one) and check the expectations.                |
|--------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------|
| [`merge_text`](_autosummary/hatchway.apply.html.md#hatchway.apply.merge_text)(current, patch)                      | `current` with the patch's tables in: a rule replaces the rule with the same `match`, a class table the same class table. |
| [`read_requests`](_autosummary/hatchway.apply.html.md#hatchway.apply.read_requests)(path)                             | One request per line of `path`; blank lines and lines starting with `#` are skipped.                                      |

### Exceptions

| [`PatchError`](_autosummary/hatchway.apply.html.md#hatchway.apply.PatchError)   | The patch or the profile it is applied to is not something this command can merge.   |
|---------------------------------------------------------------|--------------------------------------------------------------------------------------|

### *exception* hatchway.apply.PatchError

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

The patch or the profile it is applied to is not something this command can merge.

### hatchway.apply.apply_patch(patch, `*`, expect_allowed=(), expect_refused=(), flag=None, profile=None, apply=False, settings)

Merge `patch` into the private profile `profile` (default: the configured one) and check the expectations.

Without `apply` the result is computed in a scratch copy of the config folder and
nothing real changes. With it, the profile is backed up, written, checked as the gate
will see it, and restored (a flag this call created removed too) when any expectation
fails. `mode` in the result is `dry-run`, `applied` or `restored`; `ok` says
whether every expectation held.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.apply.merge_text(current, patch)

`current` with the patch’s tables in: a rule replaces the rule with the same `match`, a class table the same class table.

Returns the new text and `{"replaced": [...], "added": [...]}` (rule matches and
class names). Everything else in `current` is kept as written.

```pycon
>>> new, report = merge_text(
...     '[[rule]]\nmatch = ["a"]\nargv = ["a"]\n',
...     '[[rule]]\nmatch = ["a"]\nargv = ["a", "-q"]\n',
... )
>>> report, new.count("[[rule]]"), '"-q"' in new
({'replaced': ['a'], 'added': []}, 1, True)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.apply.read_requests(path)

One request per line of `path`; blank lines and lines starting with `#` are skipped.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]


# _autosummary/hatchway.audit.html.md

# hatchway.audit

An attributed audit page from the gate’s `calls.jsonl`: who changed what, and when.

The gate appends one line per request (agent, client, rule, outcome), never the command’s
output; a request it runs gets two, a `start` before and an `end` after, which the page
pairs into one row (a start with no end is shown as such: the connection dropped, or it still
runs). [`audit_page()`](_autosummary/hatchway.audit.html.md#hatchway.audit.audit_page) turns those lines into one self-contained HTML page a phone can
read: newest first, grouped by day, one row per request that changed something (an allowed
request of any class but `read`, marked failed when it exited non-zero, since it may have
done part of its work); reads, refusals and the rest are on the page too, shown by a
checkbox that needs no script.

Every field comes from a caller, so in every field what is unprintable (bidi overrides,
escapes, zero-width characters) is shown as `�` and everything is escaped, and the
page shows only what the log holds. Who made a call is said only when the log holds an identity a server checked: the
`auth=` part of `client`, the OAuth client id this machine’s MCP server authenticated
([`hatchway.mcp.client_label()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.client_label)). Everything else a caller says about itself (`claimed=`,
`ua=`, a far caller’s `relayed_client`) is shown as a claim beside the word
unattributed, never guessed from the agent’s key.

```pycon
>>> rows = audit_rows([{"ts": "2026-12-20T10:00:00+00:00", "agent": "muse",
...     "request": "notes add x", "decision": "allowed", "class": "write",
...     "client": "auth=phone-app ua=Muse/2"}])
>>> rows[0].changed, rows[0].who, rows[0].claim
(True, 'phone-app', 'ua=Muse/2')
```

### Module Attributes

| [`READ_CLASS`](_autosummary/hatchway.audit.html.md#hatchway.audit.READ_CLASS)     | the class a reading rule has; an allowed request of any other class changed something                                          |
|-----------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------|
| [`DFLT_SINCE`](_autosummary/hatchway.audit.html.md#hatchway.audit.DFLT_SINCE)     | the window `hatchway audit` covers when `--since` is not given                                                                 |
| [`FIELD_LIMIT`](_autosummary/hatchway.audit.html.md#hatchway.audit.FIELD_LIMIT)    | the most characters of one field the page shows (the gate keeps at most 500 of a request)                                      |
| [`MAX_STATUS`](_autosummary/hatchway.audit.html.md#hatchway.audit.MAX_STATUS)     | the largest exit status (or signal, negative) a run can end with; a larger one is forged                                       |
| [`RAN_WORD_CHARS`](_autosummary/hatchway.audit.html.md#hatchway.audit.RAN_WORD_CHARS) | How much of each word of a command, and of the whole of it, a row shows.                                                       |
| [`RAN_CHARS`](_autosummary/hatchway.audit.html.md#hatchway.audit.RAN_CHARS)      | How much of each word of a command, and of the whole of it, a row shows.                                                       |
| [`SYSTEM_TREES`](_autosummary/hatchway.audit.html.md#hatchway.audit.SYSTEM_TREES)   | the links there (`/dev/stdout`) and the files they lead to belong to the system or to a process, not to whoever reads the log. |
| [`MAX_LINK_HOPS`](_autosummary/hatchway.audit.html.md#hatchway.audit.MAX_LINK_HOPS)  | how many links [`out_refusal()`](_autosummary/hatchway.audit.html.md#hatchway.audit.out_refusal) follows before it gives up on a chain            |

### Functions

| [`audit_page`](_autosummary/hatchway.audit.html.md#hatchway.audit.audit_page)(records, \*[, since, unreadable, ...])   | One self-contained HTML page of `records` (see the module docstring).                                                                                                                                                                          |
|------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`audit_rows`](_autosummary/hatchway.audit.html.md#hatchway.audit.audit_rows)(records, \*[, since])                    | The rows of `records` from `since` on, newest first (records with no readable time are left out: [`audit_page()`](_autosummary/hatchway.audit.html.md#hatchway.audit.audit_page) counts them).                                                                   |
| [`out_refusal`](_autosummary/hatchway.audit.html.md#hatchway.audit.out_refusal)(path)                                   | Why `hatchway audit --out` must not write `path`, or None when it may.                                                                                                                                                                         |
| [`parse_since`](_autosummary/hatchway.audit.html.md#hatchway.audit.parse_since)(text, \*[, now, tz])                    | The start of the window `text` names: a span back from `now` (`30m`, `24h`, `7d`, `2w`) or a date or time (`2026-12-01`, `2026-12-01T09:00`), read in `tz` (default: this machine's zone, as the page shows its days) unless it names its own. |
| [`read_calls`](_autosummary/hatchway.audit.html.md#hatchway.audit.read_calls)(path, \*[, since])                       | The records of `calls.jsonl` at `path` from `since` on, and how many lines could not be read (not a JSON object, or no readable time).                                                                                                         |
| [`write_page`](_autosummary/hatchway.audit.html.md#hatchway.audit.write_page)(path, page)                              | Write `page` to `path`, readable by its owner only (it holds the gate's log): a new file put in place, so a symlink or another user's file at `path` is replaced, never written through.                                                       |

### Classes

| [`AuditRow`](_autosummary/hatchway.audit.html.md#hatchway.audit.AuditRow)(when, agent, who, attributed, ...)   | One logged request, as the page shows it.   |
|------------------------------------------------------------------------------------------------|---------------------------------------------|

### *class* hatchway.audit.AuditRow(when, agent, who, attributed, request, decision, klass, status, reason, via, seconds='', ended=True, claim='', ran='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One logged request, as the page shows it.

#### *property* changed *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

what the page is for (failed or not).

* **Type:**
  An allowed request of a writing class

#### claim *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

what the caller said about itself, unchecked (`claimed=`, `ua=`, a relayed client)

#### ended *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= True*

False for a request whose start was logged and whose end was not

#### *property* outcome *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

the decision and class, and how a run ended.

* **Type:**
  What the row’s tag says

#### ran *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

the command an allowed request ran, when `request` does not hold all of it

### hatchway.audit.DFLT_SINCE *= '7d'*

the window `hatchway audit` covers when `--since` is not given

### hatchway.audit.FIELD_LIMIT *= 1000*

the most characters of one field the page shows (the gate keeps at most 500 of a request)

### hatchway.audit.MAX_LINK_HOPS *= 40*

how many links [`out_refusal()`](_autosummary/hatchway.audit.html.md#hatchway.audit.out_refusal) follows before it gives up on a chain

### hatchway.audit.MAX_STATUS *= 255*

the largest exit status (or signal, negative) a run can end with; a larger one is forged

### hatchway.audit.RAN_CHARS *= 600*

How much of each word of a command, and of the whole of it, a row shows.

### hatchway.audit.RAN_WORD_CHARS *= 80*

How much of each word of a command, and of the whole of it, a row shows.

### hatchway.audit.READ_CLASS *= 'read'*

the class a reading rule has; an allowed request of any other class changed something

### hatchway.audit.SYSTEM_TREES *= ('/dev', '/proc')*

the links there (`/dev/stdout`) and the files they
lead to belong to the system or to a process, not to whoever reads the log.

* **Type:**
  Where a page must never be put

### hatchway.audit.audit_page(records, `*`, since=None, unreadable=0, tz=None, title='hatchway audit', now=None)

One self-contained HTML page of `records` (see the module docstring).

`tz` is the zone the days and times are shown in (default: this machine’s; each time’s
own offset is in its tooltip, so a window across a clock change reads right);
`unreadable` is the count of log lines [`read_calls()`](_autosummary/hatchway.audit.html.md#hatchway.audit.read_calls) could not read, said on the
page so a damaged log never reads as a quiet one.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.audit.audit_rows(records, `*`, since=None)

The rows of `records` from `since` on, newest first (records with no readable
time are left out: [`audit_page()`](_autosummary/hatchway.audit.html.md#hatchway.audit.audit_page) counts them).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`AuditRow`](_autosummary/hatchway.audit.html.md#hatchway.audit.AuditRow)]

### hatchway.audit.out_refusal(path)

Why `hatchway audit --out` must not write `path`, or None when it may.

The page replaces `path` itself ([`write_page()`](_autosummary/hatchway.audit.html.md#hatchway.audit.write_page)), so what `path` is matters,
not only what it leads to: a FIFO, a device, or a link to one, and anything in or
reached through `/dev` or `/proc`, where `/dev/stdout` leads to
`/proc/self/fd/1`, which reads as a regular file when stdout is one (#142). A file
on a tmpfs under `/dev` (`/dev/shm`) is refused too.

```pycon
>>> out_refusal(Path('/dev/stdout'))
'in or reached through /dev or /proc'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.audit.parse_since(text, `*`, now=None, tz=None)

The start of the window `text` names: a span back from `now` (`30m`, `24h`,
`7d`, `2w`) or a date or time (`2026-12-01`, `2026-12-01T09:00`), read in `tz`
(default: this machine’s zone, as the page shows its days) unless it names its own.

```pycon
>>> now = datetime(2026, 12, 20, 12, tzinfo=UTC)
>>> parse_since("7d", now=now).isoformat()
'2026-12-13T12:00:00+00:00'
>>> parse_since("2026-12-01", tz=UTC).isoformat()
'2026-12-01T00:00:00+00:00'
>>> parse_since("")
Traceback (most recent call last):
...
ValueError: --since '': give a span (30m, 24h, 7d, 2w) or a date (2026-12-01)
>>> parse_since("soon")
Traceback (most recent call last):
...
ValueError: --since 'soon': give a span (30m, 24h, 7d, 2w) or a date (2026-12-01)
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)

### hatchway.audit.read_calls(path, `*`, since=None)

The records of `calls.jsonl` at `path` from `since` on, and how many lines could
not be read (not a JSON object, or no readable time). Read line by line: only the window
is kept, however long the log has grown.

A missing log is an empty one.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)], [`int`](https://docs.python.org/3/builtins/functions.html#int)]

### hatchway.audit.write_page(path, page)

Write `page` to `path`, readable by its owner only (it holds the gate’s log): a new
file put in place, so a symlink or another user’s file at `path` is replaced, never
written through.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)


# _autosummary/hatchway.check.html.md

# hatchway.check

Check a private profile against the rules it shadows.

A machine’s private profile that redefines a bundled rule (to narrow its repository pattern,
say) replaces it whole, so a later fix to the bundled rule never reaches that machine, and a
restated rule without `class` quietly becomes a `read` rule, outside the gate of its
class. [`check_profile()`](_autosummary/hatchway.check.html.md#hatchway.check.check_profile) finds both: for each rule a profile file defines it looks for a
rule of the same `tool` (else the same `match`) in the reference profiles, which are the
ones installed packages contribute and the bundled ones, and reports what differs.

A reference profile is never checked against itself; a rule whose only differences are its
patterns (`positional_pattern`, a value flag’s `pattern`) is still reported, as a copy that
will not follow fixes, and says so. Whether a restated pattern narrows the bundled one or widens
it is not decided here (no regular-expression comparison is): it is labelled `(pattern)`, and
the finding points at `[[narrow]]`, which keeps the bundled pattern beside the new one and so
can only narrow.

```pycon
>>> Finding("p", "read_issue", "shadows", "restates a bundled rule").line()
'p: read_issue: shadows: restates a bundled rule'
```

### Module Attributes

| [`PATTERN_FIELDS`](_autosummary/hatchway.check.html.md#hatchway.check.PATTERN_FIELDS)   | listed apart, since a restated pattern may narrow the bundled rule (what a private profile is for) or widen it, which this check cannot tell.                                 |
|-------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`PLACEHOLDERS`](_autosummary/hatchway.check.html.md#hatchway.check.PLACEHOLDERS)     | values tried for a positional or a flag's value when a check needs one the rule accepts: the first that fits the pattern is used (no general way to make a value fit a regex) |
| [`INFORMATIONAL`](_autosummary/hatchway.check.html.md#hatchway.check.INFORMATIONAL)    | Finding kinds that report what a profile does without calling it a problem.                                                                                                   |
| [`REFUSED_AT_LOAD`](_autosummary/hatchway.check.html.md#hatchway.check.REFUSED_AT_LOAD)  | the gate would refuse every request.                                                                                                                                          |

### Functions

| [`check_profile`](_autosummary/hatchway.check.html.md#hatchway.check.check_profile)([name_or_path, settings])   | What the profile file `name_or_path` (default: the configured one) does to the rules it shadows, and whether it loads at all.   |
|--------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------|

### Classes

| [`Finding`](_autosummary/hatchway.check.html.md#hatchway.check.Finding)(profile, rule, kind, message)   | One thing a profile file does that its reader should know about.   |
|------------------------------------------------------------------------------------------|--------------------------------------------------------------------|

### *class* hatchway.check.Finding(profile, rule, kind, message)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One thing a profile file does that its reader should know about.

#### *property* informational *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

Said for the reader’s benefit; neither `--strict` nor a load warning counts it.

#### kind *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

“shadows”, “drops-class”, “drop-still-allowed”, “narrow-still-allowed”,
“duplicate-name”, “duplicate-match”, “invalid”, “never-allowed”, “not-served”,
“ignored”, or “narrows” (informational)

#### *property* refused_at_load *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

The profile does not load at all, so `check-profile` fails even without `--strict`.

### hatchway.check.INFORMATIONAL *= frozenset({'narrows'})*

Finding kinds that report what a profile does without calling it a problem.

### hatchway.check.PATTERN_FIELDS *= frozenset({'positional_also', 'positional_pattern'})*

listed apart, since a restated pattern may narrow the
bundled rule (what a private profile is for) or widen it, which this check cannot tell.

* **Type:**
  `rule` fields that hold patterns

### hatchway.check.PLACEHOLDERS *= ('x', 'a', '1', 'main', 'file.txt', 'x/y', 'x-1', 'A')*

values tried for a positional or a flag’s value when a check needs one the rule accepts:
the first that fits the pattern is used (no general way to make a value fit a regex)

### hatchway.check.REFUSED_AT_LOAD *= frozenset({'duplicate-match', 'duplicate-name', 'invalid'})*

the gate would refuse every request.

* **Type:**
  Finding kinds the profile is refused for when it loads

### hatchway.check.check_profile(name_or_path=None, `*`, settings=None)

What the profile file `name_or_path` (default: the configured one) does to the rules it
shadows, and whether it loads at all.

A profile that is itself contributed or bundled has nothing to shadow, but is still
checked for what would refuse it (and so every profile that extends it).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Finding`](_autosummary/hatchway.check.html.md#hatchway.check.Finding)]


# _autosummary/hatchway.clock.html.md

# hatchway.clock

Times in an answer, in the reader’s own zone, with the zone named.

The commands behind a connector print UTC (a server’s clock, ISO timestamps). A model
that speaks those to a person compares them with the person’s own clock, and gets it
wrong by the offset: “16:18 UTC” was read as an hour ago in Paris when it was six
minutes. [`localize()`](_autosummary/hatchway.clock.html.md#hatchway.clock.localize) rewrites every time that is marked as UTC into the given zone
and names the zone, and leaves everything else alone (an id that embeds a compact
timestamp, a time with no zone, a time already in another zone, a date that does not
exist). When it rewrote any, it adds one first line with the zone and the current time,
so “how long ago” can be worked out from the answer itself.

### Functions

| [`localize`](_autosummary/hatchway.clock.html.md#hatchway.clock.localize)(text, tz, \*[, now])   | `text` with every UTC-marked time shown in `tz`, the zone named.       |
|----------------------------------------------------------------------------------|------------------------------------------------------------------------|
| [`zone`](_autosummary/hatchway.clock.html.md#hatchway.clock.zone)(name)                      | `name` as a `tzinfo` (an IANA name such as `Europe/Paris`), or `None`. |

### hatchway.clock.localize(text, tz, `*`, now=None)

`text` with every UTC-marked time shown in `tz`, the zone named.

```pycon
>>> now = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
>>> print(localize("ready at 2026-12-04T18:24:02Z, asked 18:17 UTC", 'Europe/Paris', now=now))
(times in Europe/Paris; now Fri 4 Dec 19:30 CET)
ready at 2026-12-04 19:24 CET, asked 19:17 CET
>>> localize("id 20261201T151433Z-48d04132, at 10:00, UTC+1", 'Europe/Paris', now=now)
'id 20261201T151433Z-48d04132, at 10:00, UTC+1'
>>> localize("2026-12-04T18:24:02Z", None)
'2026-12-04T18:24:02Z'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.clock.zone(name)

`name` as a `tzinfo` (an IANA name such as `Europe/Paris`), or `None`.

```pycon
>>> zone('UTC') is UTC
True
>>> zone(None) is None
True
>>> zone('Mars/Olympus')
Traceback (most recent call last):
  ...
ValueError: unknown time zone 'Mars/Olympus'; name one like 'Europe/Paris'
```

* **Return type:**
  [`tzinfo`](https://docs.python.org/3/library/datetime.html#datetime.tzinfo) | [`None`](https://docs.python.org/3/builtins/constants.html#None)


# _autosummary/hatchway.config.html.md

# hatchway.config

Where hatchway keeps its configuration and its records, and how a profile is found.

Config: `$HATCHWAY_CONFIG_DIR` or `~/.config/hatchway/` (`config.toml`, the flag
files such as `allow-dispatch`, optional user profiles in `profiles/`).
Data: `$HATCHWAY_DATA_DIR` or `~/.local/share/hatchway/` (`calls.jsonl`, the
snapshot in `out/`, backups of files hatchway edited in `backups/`).

A profile name is looked up in three places, first found wins: the config folder’s
`profiles/`, then the folders installed packages contribute through the entry-point group
`hatchway.profiles` (so a product built on hatchway ships its own profiles, and every
machine that installs it finds them with no config line), then hatchway’s bundled ones.
`hatchway profiles` prints where each name resolves.

The config file is optional; every key has a default:

```default
profile = "claude-fleet"      # a bundled profile name, or a path to a .toml
path = ["/opt/bin"]           # prepended to PATH for the commands the gate runs
timeout = 120                 # seconds before a command is stopped
[roots]                       # directories file rules may serve, by name
ledger = "~/.local/share/crowsnest/ledger"
[dispatch]
roots = ["~/projects"]        # where a dispatch (spawn) may start a session
[trees.files]                 # folders a tree rule may list and read (hatchway.tree)
roots = { PP = "~/projects" }
deny = ["~/projects/clients"] # added to the built-in floor (keys, secrets, hidden files)
[snapshot]
to = ""                       # optional extra copy: a local dir or host:path (rsync)
```

### Module Attributes

| [`MAX_TIMEOUT`](_autosummary/hatchway.config.html.md#hatchway.config.MAX_TIMEOUT)                | far under what overflows the system's timers.                                                                                                                              |
|-----------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`DFLT_BUSY_WAIT`](_autosummary/hatchway.config.html.md#hatchway.config.DFLT_BUSY_WAIT)             | Seconds a concurrent call queues on the per-agent lock before it is answered `busy`.                                                                                       |
| [`MAX_BUSY_WAIT`](_autosummary/hatchway.config.html.md#hatchway.config.MAX_BUSY_WAIT)              | a call waiting holds an sshd session open.                                                                                                                                 |
| [`DFLT_BUSY_QUEUE`](_autosummary/hatchway.config.html.md#hatchway.config.DFLT_BUSY_QUEUE)            | How many calls per agent may wait at once; one more is answered `busy` straight away.                                                                                      |
| [`PROFILES_ENTRY_POINT_GROUP`](_autosummary/hatchway.config.html.md#hatchway.config.PROFILES_ENTRY_POINT_GROUP) | Entry-point group through which an installed package contributes a folder of profiles. Each entry point names a package (`module`) whose folder holds `*.toml` profiles::. |
| [`Changed`](_autosummary/hatchway.config.html.md#hatchway.config.Changed)                    | a rule's `match`, mapped to the name of the profile that changed it (dropped, narrowed or restated it), carried up through every profile that extends that one             |

### Functions

| `config_dir`()                                                                                 |                                                                                                                                                                                                                                                                         |
|------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`contributed_profile_dirs`](_autosummary/hatchway.config.html.md#hatchway.config.contributed_profile_dirs)([group])             | The profile folders installed packages contribute, in entry-point name order.                                                                                                                                                                                           |
| `data_dir`()                                                                                   |                                                                                                                                                                                                                                                                         |
| [`dropped_matches`](_autosummary/hatchway.config.html.md#hatchway.config.dropped_matches)([name_or_path, settings])     | The `match` of every rule a `drop` took away from this profile, here or in a base, each with the name (file stem) of the profile that last changed it: the one whose `drop` it was, or one that kept another base's form of it (none for a profile that drops nothing). |
| [`dropped_rules`](_autosummary/hatchway.config.html.md#hatchway.config.dropped_rules)([name_or_path, settings])       | [`dropped_matches()`](_autosummary/hatchway.config.html.md#hatchway.config.dropped_matches), each with the rule itself as the profile it was dropped from served it (its flags, value flags and positionals): `hatchway check-profile` tries each form of it, not only its bare words (#159).    |
| [`load_profile`](_autosummary/hatchway.config.html.md#hatchway.config.load_profile)([name_or_path, settings, check]) | The profile, with `extends` resolved.                                                                                                                                                                                                                                   |
| [`load_settings`](_autosummary/hatchway.config.html.md#hatchway.config.load_settings)(\*[, config_file])              | Read `config.toml` (absent is fine) into [`Settings`](_autosummary/hatchway.config.html.md#hatchway.config.Settings).                                                                                                                                                                     |
| [`narrowed_rules`](_autosummary/hatchway.config.html.md#hatchway.config.narrowed_rules)([name_or_path, settings])      | Each rule a `[[narrow]]` narrowed, here or in a base, as it was before any narrow (its own `also` patterns kept): `hatchway check-profile` asks what the narrow took away, and only of rules a narrow touched (#170).                                                   |
| [`profile_candidates`](_autosummary/hatchway.config.html.md#hatchway.config.profile_candidates)(name, \*[, settings])      | Every file named `<name>.toml` in [`profile_dirs()`](_autosummary/hatchway.config.html.md#hatchway.config.profile_dirs), in lookup order.                                                                                                                                                     |
| [`profile_dirs`](_autosummary/hatchway.config.html.md#hatchway.config.profile_dirs)(\*[, settings])                  | Where a profile name is looked up, first found wins: config, contributed, bundled.                                                                                                                                                                                      |
| [`profile_path`](_autosummary/hatchway.config.html.md#hatchway.config.profile_path)(name_or_path, \*[, settings])    | A profile by path, else the first `<name>.toml` in [`profile_dirs()`](_autosummary/hatchway.config.html.md#hatchway.config.profile_dirs).                                                                                                                                                     |

### Classes

| [`Settings`](_autosummary/hatchway.config.html.md#hatchway.config.Settings)([profile, path, timeout, ...])   | The resolved configuration the gate and the snapshot run with.   |
|--------------------------------------------------------------------------------------------|------------------------------------------------------------------|

### Exceptions

| [`ProfileError`](_autosummary/hatchway.config.html.md#hatchway.config.ProfileError)   | A profile refused when it loads, its message naming the file the refusal is in.                                                                                                                                                                                                                           |
|-----------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`RootRefusal`](_autosummary/hatchway.config.html.md#hatchway.config.RootRefusal)    | As root, a refusal to run or point root at something another user can change ([`hatchway.install.hatchway_bin()`](_autosummary/hatchway.install.html.md#hatchway.install.hatchway_bin)): the CLI prints it as one line, as it does a [`ProfileError`](_autosummary/hatchway.config.html.md#hatchway.config.ProfileError). |
| [`UnitNotWritten`](_autosummary/hatchway.config.html.md#hatchway.config.UnitNotWritten) | A file of a launchd or systemd job, or the `config.toml` of `setup`, that cannot be written, with its path and why ([`hatchway.jobs.load_user_job()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.load_user_job)).                                                                          |

### hatchway.config.Changed

a rule’s `match`, mapped to the name of the profile that changed it (dropped, narrowed
or restated it), carried up through every profile that extends that one

alias of [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), …], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.config.DFLT_BUSY_QUEUE *= 4*

How many calls per agent may wait at once; one more is answered `busy` straight away.

### hatchway.config.DFLT_BUSY_WAIT *= 30*

Seconds a concurrent call queues on the per-agent lock before it is answered `busy`.

### hatchway.config.MAX_BUSY_WAIT *= 300*

a call waiting holds an sshd session open.

* **Type:**
  The most seconds a `busy_wait` may name

### hatchway.config.MAX_TIMEOUT *= 86400*

far under what overflows the system’s timers.

* **Type:**
  The most seconds a `timeout` may name (a day)

### hatchway.config.PROFILES_ENTRY_POINT_GROUP *= 'hatchway.profiles'*

Entry-point group through which an installed package contributes a folder of profiles.
Each entry point names a package (`module`) whose folder holds `*.toml` profiles:

```default
[project.entry-points."hatchway.profiles"]
bosun = "bosun_fleet.data.profiles"
```

### *exception* hatchway.config.ProfileError

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A profile refused when it loads, its message naming the file the refusal is in.

A `ValueError`, as every load refusal is, so a caller catching that still does.

### *exception* hatchway.config.RootRefusal

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

As root, a refusal to run or point root at something another user can change
([`hatchway.install.hatchway_bin()`](_autosummary/hatchway.install.html.md#hatchway.install.hatchway_bin)): the CLI prints it as one line, as it does a
[`ProfileError`](_autosummary/hatchway.config.html.md#hatchway.config.ProfileError). Here, beside it, so the CLI catches it without importing the
installer on the gate’s path.

### *class* hatchway.config.Settings(profile='claude-fleet', path=list(), timeout=120, busy_wait=30, busy_queue=4, roots=dict(), dispatch_roots=list(), trees=dict(), snapshot_to='', mcp_default='on', config_dir=config_dir(), data_dir=data_dir())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The resolved configuration the gate and the snapshot run with.

#### all_roots()

File-rule roots: `out` (the snapshot) always, plus the configured ones.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### mcp_default *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'on'*

how a class that does not say `mcp` is reached over MCP (`config.toml` `[mcp] default`):
`on` (the long-standing behaviour) or `flag` (needs `allow-mcp-NAME`)

#### served_trees()

The configured trees, each also refusing the gate’s own config and records.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)]

#### trees *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Tree](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)]*

the folders each tree rule may read, parsed (a bad table raises)

* **Type:**
  `[trees.NAME]`

### *exception* hatchway.config.UnitNotWritten

Bases: [`OSError`](https://docs.python.org/3/builtins/exceptions.html#OSError)

A file of a launchd or systemd job, or the `config.toml` of `setup`, that cannot be
written, with its path and why ([`hatchway.jobs.load_user_job()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.load_user_job)). Here for the reason [`RootRefusal`](_autosummary/hatchway.config.html.md#hatchway.config.RootRefusal) is.

### hatchway.config.contributed_profile_dirs(group='hatchway.profiles')

The profile folders installed packages contribute, in entry-point name order.

Each entry point’s value is a dotted package name; its folder is found without
importing it (`_folder_of()`). A contribution whose folder cannot be found is
skipped with a line on stderr: one broken package must not stop the gate answering
with every other profile. Read once per process (`cache_clear()` to read again): the
gate is a new process per call and sees an install at once; a long-lived server (the
MCP connector) sees one after a restart.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.config.dropped_matches(name_or_path='claude-fleet', `*`, settings=None)

The `match` of every rule a `drop` took away from this profile, here or in a base,
each with the name (file stem) of the profile that last changed it: the one whose `drop`
it was, or one that kept another base’s form of it (none for a profile that drops nothing).

A rule the profile serves again (restated by `[[rule]]`) is not listed.
`hatchway check-profile` asks of each whether another rule still allows its request.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.config.dropped_rules(name_or_path='claude-fleet', `*`, settings=None)

[`dropped_matches()`](_autosummary/hatchway.config.html.md#hatchway.config.dropped_matches), each with the rule itself as the profile it was dropped from
served it (its flags, value flags and positionals): `hatchway check-profile` tries
each form of it, not only its bare words (#159).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)], [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### hatchway.config.load_profile(name_or_path='claude-fleet', `*`, settings=None, check=False)

The profile, with `extends` resolved.

`check=True` also fills `Profile.warnings` with what
[`hatchway.check.check_profile()`](_autosummary/hatchway.check.html.md#hatchway.check.check_profile) finds (a rule redefined from a bundled one, a class
dropped, or a refusal at load, which loads the profile a second time). It is for
long-lived callers that can say so (the MCP server, `setup`), not the gate, which is
a new process per request and must not pay for it or print it.

* **Return type:**
  [`Profile`](_autosummary/hatchway.policy.html.md#hatchway.policy.Profile)

### hatchway.config.load_settings(`*`, config_file=None, \*\*overrides)

Read `config.toml` (absent is fine) into [`Settings`](_autosummary/hatchway.config.html.md#hatchway.config.Settings).

* **Return type:**
  [`Settings`](_autosummary/hatchway.config.html.md#hatchway.config.Settings)

### hatchway.config.narrowed_rules(name_or_path='claude-fleet', `*`, settings=None)

Each rule a `[[narrow]]` narrowed, here or in a base, as it was before any narrow
(its own `also` patterns kept): `hatchway check-profile` asks what the narrow took
away, and only of rules a narrow touched (#170).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.config.profile_candidates(name, `*`, settings=None)

Every file named `<name>.toml` in [`profile_dirs()`](_autosummary/hatchway.config.html.md#hatchway.config.profile_dirs), in lookup order.

The first is what `name` means; a later one is what that first one shadows (and what a
profile of the same name extends: `extends = "claude-ai"` in a local `claude-ai.toml`).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### hatchway.config.profile_dirs(`*`, settings=None)

Where a profile name is looked up, first found wins: config, contributed, bundled.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### hatchway.config.profile_path(name_or_path, `*`, settings=None)

A profile by path, else the first `<name>.toml` in [`profile_dirs()`](_autosummary/hatchway.config.html.md#hatchway.config.profile_dirs).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)


# _autosummary/hatchway.connector.html.md

# hatchway.connector

Serve a profile to claude.ai from your own machine: OAuth for exactly one identity, behind a tunnel.

`hatchway mcp --http` serves on 127.0.0.1 with no authentication. claude.ai needs a public
HTTPS URL and OAuth, so this module adds the missing part (FastMCP’s OAuth proxy does the
protocol: client registration, consent screen, encrypted token store) and the one rule
FastMCP leaves to the caller: **an allowlist of exactly one identity**, checked on every
request. Anyone else who signs in to the identity provider is refused, and the refusal is
logged like any other call.

The pieces, each usable alone:

- [`parse_allow()`](_autosummary/hatchway.connector.html.md#hatchway.connector.parse_allow): `github:<login>` or `google:<email>` -> [`Allow`](_autosummary/hatchway.connector.html.md#hatchway.connector.Allow).
- [`identity_allowed()`](_autosummary/hatchway.connector.html.md#hatchway.connector.identity_allowed): the pure check of an access token’s claims against it.
- [`OneIdentity`](_autosummary/hatchway.connector.html.md#hatchway.connector.OneIdentity): the FastMCP middleware that applies it to every request.
- [`mk_connector()`](_autosummary/hatchway.connector.html.md#hatchway.connector.mk_connector): the server (profile + provider + allowlist + persistent token store).
- [`connector_units()`](_autosummary/hatchway.connector.html.md#hatchway.connector.connector_units): the launchd agent or systemd user unit that keeps it running.
- [`funnel_line()`](_autosummary/hatchway.connector.html.md#hatchway.connector.funnel_line) / [`probe()`](_autosummary/hatchway.connector.html.md#hatchway.connector.probe): what to run for the public URL, and whether it answers.

The tunnel stays outside (`tailscale funnel` or a Cloudflare tunnel): hatchway prints the
line and checks the URL, it does not manage the tunnel. The OAuth app’s client id and secret are
read from the environment (`HATCHWAY_OAUTH_CLIENT_ID`, `HATCHWAY_OAUTH_CLIENT_SECRET`) or
from `connector.json` in the config folder, written by `hatchway connector --set-credentials`
(the secret is read with echo off, never as an argument).

### Module Attributes

| [`PROVIDERS`](_autosummary/hatchway.connector.html.md#hatchway.connector.PROVIDERS)   | the identity providers, and the claim that names the one person   |
|--------------------------------------------------------------|-------------------------------------------------------------------|

### Functions

| [`connector_units`](_autosummary/hatchway.connector.html.md#hatchway.connector.connector_units)(argv, \*, log[, home, platform])   | The file that keeps `argv` running: a launchd agent (macOS) or a systemd user unit (Linux).                                                                                  |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`credentials`](_autosummary/hatchway.connector.html.md#hatchway.connector.credentials)(settings, \*[, environ])               | The OAuth app's `(client_id, client_secret)`: the environment first, else the config file.                                                                                   |
| [`funnel_line`](_autosummary/hatchway.connector.html.md#hatchway.connector.funnel_line)([port])                                | The line that publishes the local port on the machine's own HTTPS name (Tailscale Funnel).                                                                                   |
| [`hatchway_bin_for_service`](_autosummary/hatchway.connector.html.md#hatchway.connector.hatchway_bin_for_service)()                         | The hatchway executable a service should run (the one that is installed here).                                                                                               |
| [`identity_allowed`](_autosummary/hatchway.connector.html.md#hatchway.connector.identity_allowed)(claims, allow)                    | True only when the token's claim for this provider is exactly the allowed identity.                                                                                          |
| [`middleware`](_autosummary/hatchway.connector.html.md#hatchway.connector.middleware)(allow, \*, settings[, token_getter])    | The middleware instance enforcing `allow`; `token_getter` is a test seam.                                                                                                    |
| [`mk_connector`](_autosummary/hatchway.connector.html.md#hatchway.connector.mk_connector)(profile, \*, allow, public_url)       | A FastMCP server for `profile` that only `allow` can reach, over OAuth.                                                                                                      |
| [`mk_provider`](_autosummary/hatchway.connector.html.md#hatchway.connector.mk_provider)(allow, \*, public_url, client_id, ...) | The FastMCP OAuth provider for `allow.provider` (client registration, consent, tokens).                                                                                      |
| [`parse_allow`](_autosummary/hatchway.connector.html.md#hatchway.connector.parse_allow)(spec)                                  | `'github:octocat'` -> `Allow('github', 'octocat')`; anything else is an error.                                                                                               |
| [`probe`](_autosummary/hatchway.connector.html.md#hatchway.connector.probe)(public_url, \*[, timeout])                   | Whether the public URL answers like this connector: its OAuth discovery document is served.                                                                                  |
| [`save_credentials`](_autosummary/hatchway.connector.html.md#hatchway.connector.save_credentials)(client_id, client_secret, ...)    | Write the OAuth app's credentials to the config folder, mode 0600 (backing up nothing: one small file).                                                                      |
| [`signing_secret`](_autosummary/hatchway.connector.html.md#hatchway.connector.signing_secret)(settings)                           | A random secret made once and kept (mode 0600) under the data folder: it signs the tokens handed to claude.ai and keys the encrypted token store, so both survive a restart. |
| [`token_store`](_autosummary/hatchway.connector.html.md#hatchway.connector.token_store)(settings, secret)                      | The OAuth proxy's client storage: files, encrypted with a key derived from `secret`.                                                                                         |

### Classes

| [`Allow`](_autosummary/hatchway.connector.html.md#hatchway.connector.Allow)(provider, who)   | The one identity that may use the connector: a provider and who, as it names them.     |
|-------------------------------------------------------------------------|----------------------------------------------------------------------------------------|
| [`OneIdentity`](_autosummary/hatchway.connector.html.md#hatchway.connector.OneIdentity)()          | FastMCP middleware: every request must carry the allowed identity, else it is refused. |

### *class* hatchway.connector.Allow(provider, who)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The one identity that may use the connector: a provider and who, as it names them.

### *class* hatchway.connector.OneIdentity

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

FastMCP middleware: every request must carry the allowed identity, else it is refused.

Built lazily as a `fastmcp.server.middleware.Middleware` subclass ([`middleware()`](_autosummary/hatchway.connector.html.md#hatchway.connector.middleware)), so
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

`classes` as in [`hatchway.mcp.mk_server()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_server) (default: the profile’s `serve`, else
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
  [`Allow`](_autosummary/hatchway.connector.html.md#hatchway.connector.Allow)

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


# _autosummary/hatchway.install.html.md

# hatchway.install

Putting a hatch on a machine: the `authorized_keys` line, the snapshot timer, the skills.

Every function here is idempotent, backs a file up before changing it (into
`<data>/backups/`), and has a `dry_run` that says what it would do.

### Module Attributes

| [`TAILNET_WORD`](_autosummary/hatchway.install.html.md#hatchway.install.TAILNET_WORD)         | the whole tailnet range, on purpose.                                                                                                                                                                                                                                                                                                     |
|-----------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`WHENTHEN_INTENT`](_autosummary/hatchway.install.html.md#hatchway.install.WHENTHEN_INTENT)      | the key of the intent the job runs (data/intents/hatchway-snapshot.json)                                                                                                                                                                                                                                                                 |
| [`ROOT_PATH`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_PATH)            | the folders on `PATH` for whenthen run as root, after root's own `~/.local/bin`, each kept only when no user other than root can write it ([`root_only_folder()`](_autosummary/hatchway.install.html.md#hatchway.install.root_only_folder); Homebrew's `/usr/local/bin` on an Intel Mac is its admin user's), so the job whenthen saves never runs a planted command |
| [`ROOT_HARMLESS_PYTHON`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_HARMLESS_PYTHON) | as root every other `PYTHON*` one is refused (`PYTHONPYCACHEPREFIX` serves a planted `.pyc`, `PYTHONWARNINGS` and `PYTHONBREAKPOINT` import a module they name)                                                                                                                                                                          |
| [`ROOT_REFUSED`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_REFUSED)         | as root, a variable that moves a folder hatchway or whenthen reads or writes, or that shapes this interpreter (its import path, what it imports), is refused                                                                                                                                                                             |
| [`ROOT_KEPT`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_KEPT)            | they move no folder (whenthen's task variables, the reader's time zone, the connector's OAuth app, the ssh agent's socket when it is root's own ([`root_env()`](_autosummary/hatchway.install.html.md#hatchway.install.root_env)), the terminal, a proxy: TLS is still checked against root's CAs)                                                           |
| [`ROOT_RUNTIME_DIR`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_RUNTIME_DIR)     | root's own runtime folder (systemd-logind's, root's alone)                                                                                                                                                                                                                                                                               |
| [`ROOT_OWNERS`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_OWNERS)          | root alone (a test stands in for root with its own)                                                                                                                                                                                                                                                                                      |

### Functions

| [`authorize`](_autosummary/hatchway.install.html.md#hatchway.install.authorize)(public_key, \*, agent[, profile, ...])   | Add (or confirm) the gate's line for `public_key`, keeping every other line.                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `backup`(path, \*, settings)                                                                        |                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`check_keys`](_autosummary/hatchway.install.html.md#hatchway.install.check_keys)([authorized_keys])                      | The gate's lines in `authorized_keys` whose `from=` admits more than one machine.                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| [`foreign_python_code`](_autosummary/hatchway.install.html.md#hatchway.install.foreign_python_code)(\*[, executable, prefix, ...]) | What another user could change of the Python this process is, and so of what root runs when it runs `sys.executable` (#162):                                                                                                                                                                                                                                                                                                                                                                                                        |
| [`from_warning`](_autosummary/hatchway.install.html.md#hatchway.install.from_warning)(from_)                                | Why a `from=` value is wider than one machine, or `""` when it is not.                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| [`has_acl`](_autosummary/hatchway.install.html.md#hatchway.install.has_acl)(path, \*[, follow])                        | Whether `path` carries an access list that may let another user write it beyond its mode bits (#162).                                                                                                                                                                                                                                                                                                                                                                                                                               |
| [`hatchway_bin`](_autosummary/hatchway.install.html.md#hatchway.install.hatchway_bin)(\*[, euid])                           | The absolute path of this install's `hatchway` script, for the forced command.                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| [`install_schedule`](_autosummary/hatchway.install.html.md#hatchway.install.install_schedule)(\*[, every, dry_run, ...])        | Run the snapshot every `every` seconds.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| [`install_skills`](_autosummary/hatchway.install.html.md#hatchway.install.install_skills)(\*[, homes, force, dry_run])        | Link the bundled skills (and agents, if any) into each Claude home.                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| [`key_line`](_autosummary/hatchway.install.html.md#hatchway.install.key_line)(public_key, \*, agent[, profile, ...])    | The `authorized_keys` line that confines `public_key` to the gate.                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [`only_root_writes`](_autosummary/hatchway.install.html.md#hatchway.install.only_root_writes)(folder)                           | `folder` resolved, when only root can change what is in it, else `None`: it and every folder above it belong to root, and none is writable by others (a folder above may be, when it is sticky, as `/tmp`: no one else can move what root put there).                                                                                                                                                                                                                                                                               |
| [`python_command`](_autosummary/hatchway.install.html.md#hatchway.install.python_command)(\*[, euid])                         | How hatchway starts another Python of this interpreter: `-P` (never the current folder on `sys.path`), and as root also `-E`, and `-s` when this process has no user site: the check of what root's Python imports ([`foreign_python_code()`](_autosummary/hatchway.install.html.md#hatchway.install.foreign_python_code)) cannot see a `PYTHONPATH` this process ignored (`-I`), nor what an editable install in a user site it did not read would import, and a child would use both (#167).                                                                     |
| [`python_start_files`](_autosummary/hatchway.install.html.md#hatchway.install.python_start_files)([folders])                      | What decides, besides `sys.path` itself, where a new Python of this interpreter imports from: its venv's `pyvenv.cfg`, each `.pth` file of its site folders, and each module such a file imports from that folder (an editable install's finder holds the map to its checkout), with their bytes (`None`: not there).                                                                                                                                                                                                               |
| [`refuse_foreign_environment`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_environment)(\*[, euid])             | As root, a `ValueError` (a refusal) when the environment may be another user's.                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`refuse_foreign_python`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_python)(\*[, euid, packages, ...])   | As root, a `RootRefusal` when another user could change the Python that root runs ([`foreign_python_code()`](_autosummary/hatchway.install.html.md#hatchway.install.foreign_python_code), given `given`); nothing as anyone else.                                                                                                                                                                                                                                                                                                                                  |
| [`refuse_whenthen_as_root`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_whenthen_as_root)()                          | As root, a `ValueError` (a refusal) unless whenthen's store would be root's own.                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| [`resolve_from`](_autosummary/hatchway.install.html.md#hatchway.install.resolve_from)(spec)                                 | The `from=` value a `--from` argument means: `tailnet` is the whole Tailscale range, anything else is used as given.                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`revoke`](_autosummary/hatchway.install.html.md#hatchway.install.revoke)(agent, \*[, authorized_keys, dry_run, ...]) | Remove every line whose forced command is the gate for `agent`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`root_env`](_autosummary/hatchway.install.html.md#hatchway.install.root_env)(\*[, with_python, keep])                  | Root's own minimal environment: root's `HOME` (from the password database), a `PATH` of root's `~/.local/bin` and [`ROOT_PATH`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_PATH) (with `with_python`, the folder of this interpreter first, so its own scripts are found, when only root can write it: [`only_root_writes()`](_autosummary/hatchway.install.html.md#hatchway.install.only_root_writes)), root's runtime folder when there is one, a fixed locale, and each variable named in `keep` that is set (`SSH_AUTH_SOCK` only when it is root's own agent). |
| [`root_environment`](_autosummary/hatchway.install.html.md#hatchway.install.root_environment)(\*[, euid])                       | As root, refuse another user's environment ([`refuse_foreign_environment()`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_environment)), then make this process's environment root's own ([`root_env()`](_autosummary/hatchway.install.html.md#hatchway.install.root_env)): every later reader of `PATH`, `XDG_*` or `CLAUDE_CONFIG_DIR` (the config's tool folders, the commands the snapshot runs, `systemctl`, the Claude homes skills are linked into) sees root's.                                                                                              |
| [`root_only_folder`](_autosummary/hatchway.install.html.md#hatchway.install.root_only_folder)(folder)                           | Whether only root can change what `folder`, as written, names: every link met on the way sits in a folder only root changes (`_links_only_root_changes()`), and when it is there [`only_root_writes()`](_autosummary/hatchway.install.html.md#hatchway.install.only_root_writes) passes for it; when it is not (a dangling link is refused), only root can make it (its nearest folder that is there passes).                                                                                                                                                   |
| [`roots_own_agent`](_autosummary/hatchway.install.html.md#hatchway.install.roots_own_agent)(sock)                              | The path of the ssh agent at `sock`, resolved, when it is root's own, else `None`: an absolute path whose folder only root can change ([`only_root_writes()`](_autosummary/hatchway.install.html.md#hatchway.install.only_root_writes), every folder above it and the links on the way resolved), and the socket in it root's (not a link): a root-owned socket, which this takes for root's agent.                                                                                                                                                             |
| [`schedule_status`](_autosummary/hatchway.install.html.md#hatchway.install.schedule_status)()                                  | Who schedules the snapshot, and its state: the whenthen job when there is one.                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| [`schedule_units`](_autosummary/hatchway.install.html.md#hatchway.install.schedule_units)(\*[, every, binary, platform, ...]) | The files that run `hatchway snapshot` every `every` seconds, for this OS (`platform`) under `home`.                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`schedule_via_whenthen`](_autosummary/hatchway.install.html.md#hatchway.install.schedule_via_whenthen)(\*[, every, source, ...])    | Register the snapshot as a whenthen job; take over from this package's own OS timer.                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`self_test`](_autosummary/hatchway.install.html.md#hatchway.install.self_test)(\*[, settings])                          | Run the gate as sshd would (empty environment) on one allowed and one forbidden request.                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| [`setup`](_autosummary/hatchway.install.html.md#hatchway.install.setup)(public_key, \*, agent[, every, skills, ...]) | Everything a machine needs, in order, stopping before the key if the gate fails: config, self-test, authorize, snapshot and its timer, skills.                                                                                                                                                                                                                                                                                                                                                                                      |
| [`whenthen_available`](_autosummary/hatchway.install.html.md#hatchway.install.whenthen_available)(\*[, python])                   | True when `python -m whenthen --help` works under the interpreter this package runs in.                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| [`whenthen_env`](_autosummary/hatchway.install.html.md#hatchway.install.whenthen_env)(\*[, euid])                           | The environment whenthen runs in: the caller's (`None`), but as root [`root_env()`](_autosummary/hatchway.install.html.md#hatchway.install.root_env).                                                                                                                                                                                                                                                                                                                                                                                                   |
| [`write_config`](_autosummary/hatchway.install.html.md#hatchway.install.write_config)(\*[, tools, profile, settings])       | Write `config.toml` with `path` set to where `tools` live, unless one exists.                                                                                                                                                                                                                                                                                                                                                                                                                                                       |

### Classes

| [`CleanCheck`](_autosummary/hatchway.install.html.md#hatchway.install.CleanCheck)()   | The last check of root's Python that found nothing, kept by a process that lives on and given to [`refuse_foreign_python()`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_python) at each call: for the same question (`asked`), it stands exactly as long as nothing it rested on has moved (`_Seen`).   |
|-----------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|

### *class* hatchway.install.CleanCheck

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The last check of root’s Python that found nothing, kept by a process that lives on and
given to [`refuse_foreign_python()`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_python) at each call: for the same question (`asked`), it
stands exactly as long as nothing it rested on has moved (`_Seen`). One that was
refused, or that noted nothing, never stands.

### hatchway.install.ROOT_HARMLESS_PYTHON *= ('PYTHONUNBUFFERED', 'PYTHONIOENCODING', 'PYTHONDONTWRITEBYTECODE', 'PYTHONUTF8', 'PYTHONHASHSEED', 'PYTHONSAFEPATH', 'PYTHONNOUSERSITE', 'PYTHON_COLORS', 'PYTHON_GIL', 'PYTHON_CPU_COUNT', 'PYTHONFAULTHANDLER', 'PYTHONNODEBUGRANGES', 'PYTHONINTMAXSTRDIGITS', 'PYTHONWARNDEFAULTENCODING', 'PYTHONCOERCECLOCALE', 'PYTHON_BASIC_REPL')*

as root every other
`PYTHON*` one is refused (`PYTHONPYCACHEPREFIX` serves a planted `.pyc`,
`PYTHONWARNINGS` and `PYTHONBREAKPOINT` import a module they name)

* **Type:**
  the interpreter’s variables that move no folder and import nothing

### hatchway.install.ROOT_KEPT *= ('WHENTHEN_FIRE', 'WHENTHEN_JOB', 'WHENTHEN_OCCURRENCE', 'HATCHWAY_TZ', 'HATCHWAY_OAUTH_CLIENT_ID', 'HATCHWAY_OAUTH_CLIENT_SECRET', 'SSH_AUTH_SOCK', 'TERM', 'http_proxy', 'https_proxy', 'no_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY')*

they move
no folder (whenthen’s task variables, the reader’s time zone, the connector’s OAuth app,
the ssh agent’s socket when it is root’s own ([`root_env()`](_autosummary/hatchway.install.html.md#hatchway.install.root_env)), the terminal, a proxy:
TLS is still checked against root’s CAs)

* **Type:**
  as root, these are kept when the rest of the caller’s environment is dropped

### hatchway.install.ROOT_OWNERS *= frozenset({0})*

root alone (a test stands in for root with its own)

* **Type:**
  the owners whose files root may trust

### hatchway.install.ROOT_PATH *= ('/usr/local/sbin', '/usr/local/bin', '/usr/sbin', '/usr/bin', '/sbin', '/bin')*

the folders on `PATH` for whenthen run as root, after root’s own `~/.local/bin`, each
kept only when no user other than root can write it ([`root_only_folder()`](_autosummary/hatchway.install.html.md#hatchway.install.root_only_folder); Homebrew’s
`/usr/local/bin` on an Intel Mac is its admin user’s), so the job whenthen saves never
runs a planted command

### hatchway.install.ROOT_REFUSED *= re.compile('(HATCHWAY|WHENTHEN)_\\\\w\*(DIR|HOME|PATH|FILE)|(?!(?:PYTHONUNBUFFERED|PYTHONIOENCODING|PYTHONDONTWRITEBYTECODE|PYTHONUTF8|PYTHONHASHSEED|PYTHONSAFEPATH|PYTHONNOUSERSITE|PYTHON_COLORS|PYTHON_GIL|PYTHON_)*

as root, a variable that moves a folder hatchway or whenthen reads or writes, or that
shapes this interpreter (its import path, what it imports), is refused

### hatchway.install.ROOT_RUNTIME_DIR *= '/run/user/0'*

root’s own runtime folder (systemd-logind’s, root’s alone)

### hatchway.install.TAILNET_WORD *= 'tailnet'*

the whole tailnet range, on purpose.

* **Type:**
  What `--from` may say instead of an address list

### hatchway.install.WHENTHEN_INTENT *= 'hatchway-snapshot'*

the key of the intent the job runs (data/intents/hatchway-snapshot.json)

### hatchway.install.authorize(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', authorized_keys='~/.ssh/authorized_keys', replace=False, dry_run=False, settings=None)

Add (or confirm) the gate’s line for `public_key`, keeping every other line.

Returns `{"action": "added" | "ok" | "replaced" | "conflict", ...}`, plus
`"warnings"` when `from_` admits more than one machine (see [`from_warning()`](_autosummary/hatchway.install.html.md#hatchway.install.from_warning)).
A line for the same key with different options is a `conflict` unless `replace`.
The command line asks for `--from` (an address, or `tailnet`) or `--anywhere`
rather than defaulting; this function keeps the tailnet range as its default.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.check_keys(authorized_keys='~/.ssh/authorized_keys')

The gate’s lines in `authorized_keys` whose `from=` admits more than one machine.

Each finding is `{"line": <1-based number>, "agent": ..., "warning": ...}`; nothing is
changed. Lines that are not the gate’s are ignored.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.install.foreign_python_code(`*`, executable=None, prefix=None, path=None, modules=None, packages=('hatchway',), user_site=None, standard=None, finders=None, seen=None)

What another user could change of the Python this process is, and so of what root
runs when it runs `sys.executable` (#162):

- the interpreter (a script is refused, as `_roots_own_script()` refuses one) and its
  venv’s `pyvenv.cfg`, its `home`, and every place Python looks for its own library
  in, from `home` and from the interpreter (`_library_places()`);
- for this process’s own interpreter, its shared library, and the same places from there
  (`_shared_libraries()`);
- every entry of `sys.path` and every site-packages folder, there or not yet (only root
  may be able to make one): the interpreter’s own library and site-packages folders one level deep (an installer
  writes their files as root), of any other entry (a checkout a `.pth` line
  adds) and of what a link there names, all that can be imported from it
  (`_importable()`), every file and folder below;
- every folder a `.pth` file names, there or not: `site` leaves a missing one off
  `sys.path`, and whoever can make it runs code in the next Python (#167);
- the user site (`~/.local/lib/pythonX.Y/site-packages`), there or not, on or off here,
  except in a venv that never reads one (`_user_site()`);
- every module already imported: its file, and its `.pyc` or the `__pycache__` it
  would go in;
- every place an editable install sends imports (`_editable_targets()`), and where
  `packages` are imported from, every file and folder below;
- an import finder there from the start whose targets it cannot read
  (`_unknown_finders()`): named, and `packages` are then not looked up, since asking
  such a finder can run its code.

Not covered: below an entry of the interpreter’s own library and site-packages (the
standard library’s sub-packages, a dependency’s own files), for a module neither imported
yet nor in `packages`: they are taken to be root’s, as an installer run as root writes
its own copies (one told to link them from a cache, as uv’s `--link-mode hardlink`
does, needs a cache only root can write); and a
missing folder that an `import` line of a `.pth` file would add; and, in a process
started without the user site, what an `import` line there would add to a script’s own
Python (one hatchway starts is started without it too). Each argument left
out is this process’s own; `user_site=""` leaves the user site out, `modules=()` the
imported modules. `seen` is given to note what the answer rests on (`_Seen`).

```pycon
>>> foreign_python_code(executable="relative/python", prefix="none", path=[], modules=[],
...                     packages=[], user_site="", standard=[], finders=[])
['the interpreter relative/python']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.install.from_warning(from_)

Why a `from=` value is wider than one machine, or `""` when it is not.

Each entry is read as an address or network: a prefix shorter than a single host, or a
`*`/`?` wildcard, admits more than one machine. A `!` entry only narrows.

```pycon
>>> from_warning("100.101.102.103")
''
>>> "whole" in from_warning(TAILNET_FROM)
True
>>> bool(from_warning("100.64.0.0/11")), bool(from_warning("100.*")), bool(from_warning("::/0"))
(True, True, True)
>>> "every IPv4" in from_warning("0/0")
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.install.has_acl(path, `*`, follow=False)

Whether `path` carries an access list that may let another user write it beyond
its mode bits (#162). On macOS, any ACL counts. On Linux a POSIX ACL’s grants show in
the group bits through its mask, which the mode check reads, so there is nothing more.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.install.hatchway_bin(`*`, euid=None)

The absolute path of this install’s `hatchway` script, for the forced command.

As root, the forced command, the schedule and the connector’s service run it as root, so
only a script no one else can change is given (#154, `_roots_own_script()`), by its
resolved path, so a link re-pointed later changes nothing. Else a `RootRefusal`.
It must run this process’s own venv’s Python, whose imports are checked too
([`refuse_foreign_python()`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_python)): another venv’s imports cannot be told from its files
without running it (#166 review), so a script run by another Python is passed over.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.install.install_schedule(\*, every=300, dry_run=False, use_whenthen=None, source='hatchway schedule', quote='', home=None, platform=None, run=<function run>, which=<function which>)

Run the snapshot every `every` seconds.

Through whenthen when it is there (`use_whenthen=None` decides; an interval under a
minute cannot be a whenthen job), else with launchd (macOS) or a systemd user timer.
`home`, `platform`, `run` and `which` are the seams a test replaces (see
[`hatchway.jobs.load_user_job()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.load_user_job)).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.install_skills(`*`, homes=None, force=False, dry_run=False)

Link the bundled skills (and agents, if any) into each Claude home. Idempotent;
something else already at a name is reported as `conflict` and left alone.
Rows are those of `hatchway._bundled.install_bundled()`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### hatchway.install.key_line(public_key, `*`, agent, profile=None, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', binary=None)

The `authorized_keys` line that confines `public_key` to the gate.

```pycon
>>> key_line("ssh-ed25519 AAAAC3Nz hatch", agent="muse", binary="/b/hatchway")
'command="/b/hatchway gate --agent muse",restrict,from="100.64.0.0/10,fd7a:115c:a1e0::/48" ssh-ed25519 AAAAC3Nz hatch'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.install.only_root_writes(folder)

`folder` resolved, when only root can change what is in it, else `None`: it and
every folder above it belong to root, and none is writable by others (a folder above
may be, when it is sticky, as `/tmp`: no one else can move what root put there).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.python_command(`*`, euid=None)

How hatchway starts another Python of this interpreter: `-P` (never the current
folder on `sys.path`), and as root also `-E`, and `-s` when this process has no user
site: the check of what root’s Python imports ([`foreign_python_code()`](_autosummary/hatchway.install.html.md#hatchway.install.foreign_python_code)) cannot see a
`PYTHONPATH` this process ignored (`-I`), nor what an editable install in a user site
it did not read would import, and a child would use both (#167).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.install.python_start_files(folders=None)

What decides, besides `sys.path` itself, where a new Python of this interpreter
imports from: its venv’s `pyvenv.cfg`, each `.pth` file of its site folders, and each
module such a file imports from that folder (an editable install’s finder holds the map to
its checkout), with their bytes (`None`: not there). A process that lives on compares
it with what it was when it was checked ([`refuse_foreign_python()`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_python), `since`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`bytes`](https://docs.python.org/3/builtins/stdtypes.html#bytes) | [`None`](https://docs.python.org/3/builtins/constants.html#None)]

### hatchway.install.refuse_foreign_environment(`*`, euid=None)

As root, a `ValueError` (a refusal) when the environment may be another user’s.

`HOME` must be root’s home exactly as written (`sudo` without `-H` keeps the
invoker’s; a link to root’s home could be re-pointed after this check), and no variable
[`ROOT_REFUSED`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_REFUSED) matches may be set (a `HATCHWAY_*` or `WHENTHEN_*` folder, or
a `PYTHON*` variable but [`ROOT_HARMLESS_PYTHON`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_HARMLESS_PYTHON)). Other variables (`PATH`,
`XDG_*`, `CLAUDE_CONFIG_DIR`, which `su` without `-` keeps) are not refused
here: [`root_environment()`](_autosummary/hatchway.install.html.md#hatchway.install.root_environment) drops them.

What this cannot do: by the time it runs, the interpreter has already started with
`PYTHONPATH`, `PYTHONHOME` and the like, and imported the standard library through
them. The refusal stops what would follow, not what already ran. The defence is an
environment reset before Python starts: `sudo` (whose `env_reset` drops them,
without `-E` or an `env_keep` for them) or `su -`.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.refuse_foreign_python(`*`, euid=None, packages=('hatchway',), found=None, since=None, clean=None, \*\*given)

As root, a `RootRefusal` when another user could change the Python that root
runs ([`foreign_python_code()`](_autosummary/hatchway.install.html.md#hatchway.install.foreign_python_code), given `given`); nothing as anyone else.

A process that lives on gives `since`, the [`python_start_files()`](_autosummary/hatchway.install.html.md#hatchway.install.python_start_files) of its first
check: its own `sys.path` and finders are those it started with, and a Python it starts
after an install reads the new ones, so a change there is refused (#167). It gives
`clean` too: a check that found nothing is not done again for the same question while
nothing it rested on has moved, and any change, by whoever, brings the full check back.
`clean` needs `since`, where what the start files say is compared, and `modules=()`:
the modules a living process has imported, and what they hold, change in its memory, where
no note is taken.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.refuse_whenthen_as_root()

As root, a `ValueError` (a refusal) unless whenthen’s store would be root’s own.

whenthen keeps its jobs under `$WHENTHEN_DATA_DIR`, else `~/.local/share/whenthen`: in
a store another user can write, they could change the command root runs. So as root,
`HOME` must be root’s home and `WHENTHEN_DATA_DIR` unset (`su` without `-`,
`sudo -E` and `env_keep` carry it). Every whenthen call hatchway makes checks this.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.resolve_from(spec)

The `from=` value a `--from` argument means: `tailnet` is the whole Tailscale range, anything else is used as given.

```pycon
>>> resolve_from("tailnet") == TAILNET_FROM
True
>>> resolve_from("100.101.102.103")
'100.101.102.103'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.revoke(agent, `*`, authorized_keys='~/.ssh/authorized_keys', dry_run=False, settings=None)

Remove every line whose forced command is the gate for `agent`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.root_env(`*`, with_python=False, keep=())

Root’s own minimal environment: root’s `HOME` (from the password database), a
`PATH` of root’s `~/.local/bin` and [`ROOT_PATH`](_autosummary/hatchway.install.html.md#hatchway.install.ROOT_PATH) (with `with_python`, the
folder of this interpreter first, so its own scripts are found, when only root can
write it: [`only_root_writes()`](_autosummary/hatchway.install.html.md#hatchway.install.only_root_writes)), root’s runtime folder when there is one, a fixed
locale, and each variable named in `keep` that is set (`SSH_AUTH_SOCK` only when
it is root’s own agent).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.install.root_environment(`*`, euid=None)

As root, refuse another user’s environment ([`refuse_foreign_environment()`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_foreign_environment)), then
make this process’s environment root’s own ([`root_env()`](_autosummary/hatchway.install.html.md#hatchway.install.root_env)): every later reader of
`PATH`, `XDG_*` or `CLAUDE_CONFIG_DIR` (the config’s tool folders, the commands the
snapshot runs, `systemctl`, the Claude homes skills are linked into) sees root’s.

Called by the CLI before any command that writes or runs something, and by
[`setup()`](_autosummary/hatchway.install.html.md#hatchway.install.setup); a library caller of the others runs it first itself. A plain user’s
environment is left alone.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.root_only_folder(folder)

Whether only root can change what `folder`, as written, names: every link met on
the way sits in a folder only root changes (`_links_only_root_changes()`), and when
it is there [`only_root_writes()`](_autosummary/hatchway.install.html.md#hatchway.install.only_root_writes) passes for it; when it is not (a dangling link is
refused), only root can make it (its nearest folder that is there passes). A folder kept
on root’s `PATH`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.install.roots_own_agent(sock)

The path of the ssh agent at `sock`, resolved, when it is root’s own, else `None`:
an absolute path whose folder only root can change ([`only_root_writes()`](_autosummary/hatchway.install.html.md#hatchway.install.only_root_writes), every
folder above it and the links on the way resolved), and the socket in it root’s (not a
link): a root-owned socket, which this takes for root’s agent. Root’s ssh adds root’s
key to the agent it finds (`AddKeysToAgent`): never to another user’s. The resolved
path is what is kept, so a link on the way that is re-pointed later changes nothing
(a resolved path too long for a socket, about 104 bytes, makes the agent unusable).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.schedule_status()

Who schedules the snapshot, and its state: the whenthen job when there is one.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.schedule_units(`*`, every=300, binary=None, platform=None, home=None)

The files that run `hatchway snapshot` every `every` seconds, for this OS (`platform`) under `home`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.install.schedule_via_whenthen(`*`, every=300, source='hatchway schedule', quote='', dry_run=False, run_once=True)

Register the snapshot as a whenthen job; take over from this package’s own OS timer.

Order: dry run, stop the old timer, add the job, run it once. If the add fails the old
timer is put back. Returns `{"scheduler": "whenthen", "job": ..., "echo": ...}`.
A dry run writes nothing: when whenthen does not know the snapshot’s intent yet, it says
the real run adds it first, and stops there (the job’s own dry run needs the intent).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.self_test(`*`, settings=None)

Run the gate as sshd would (empty environment) on one allowed and one forbidden
request. `ok` is false if the forbidden one was allowed or the allowed one refused.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.setup(public_key, `*`, agent, every=300, skills=True, from_='100.64.0.0/10,fd7a:115c:a1e0::/48', settings=None)

Everything a machine needs, in order, stopping before the key if the gate fails:
config, self-test, authorize, snapshot and its timer, skills. Idempotent.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.install.whenthen_available(`*`, python=None)

True when `python -m whenthen --help` works under the interpreter this package runs in.

whenthen is the scheduler the fleet hands its schedules to; it is never a hard dependency.
As root, a refusal first ([`refuse_whenthen_as_root()`](_autosummary/hatchway.install.html.md#hatchway.install.refuse_whenthen_as_root)).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.install.whenthen_env(`*`, euid=None)

The environment whenthen runs in: the caller’s (`None`), but as root [`root_env()`](_autosummary/hatchway.install.html.md#hatchway.install.root_env).

whenthen saves the `PATH` it runs with into the job, and reads `XDG_*` for its
systemd clock folder: as root, neither may be another user’s.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.install.write_config(`*`, tools=('crowsnest', 'ol', 'claude', 'gh'), profile='claude-fleet', settings=None)

Write `config.toml` with `path` set to where `tools` live, unless one exists.
One that cannot be written is a [`UnitNotWritten`](_autosummary/hatchway.config.html.md#hatchway.config.UnitNotWritten), and none is left.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)


# _autosummary/hatchway.jobs.html.md

# hatchway.jobs

Write a per-user launchd agent or systemd user unit and load it: the one place that does.

`hatchway.tunnel` (an ssh tunnel that must stay up), `hatchway.install` (the snapshot
timer) and `hatchway.connector` (the server claude.ai reaches) each say what their unit files
hold; writing a command into one ([`launchd_plist()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.launchd_plist), [`systemd_exec()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.systemd_exec)) and loading it
([`load_user_job()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.load_user_job)) is the same job. Everything that touches
the system goes through the keyword arguments `platform`, `run`, `which` and `uid`,
so a test asserts on the commands and the files without a real `launchctl` or `systemctl`.

```pycon
>>> calls = []
>>> run = lambda cmd, **kw: calls.append(cmd[:3])
>>> import tempfile, pathlib
>>> d = tempfile.mkdtemp()
>>> load_user_job("job", {f"{d}/job.service": "x"}, unit="job.service", platform="linux",
...               run=run, which=lambda n: "/bin/" + n)
'systemd --user job.service'
>>> calls
[['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable']]
```

### Functions

| [`effective_uid`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.effective_uid)()                             | This process's effective user id (-1 where there is none, as on Windows).                                                                                                                     |
|----------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`launchd_plist`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.launchd_plist)(label, argv, \*\*keys)        | The launchd agent `label` that runs `argv` (no shell), with `keys` as launchd names them.                                                                                                     |
| [`load_user_job`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.load_user_job)(name, units, \*[, unit, ...]) | Write `units` (path -> text, each replaced atomically, mode 0600) and load the job; say how, or `None` when nothing here can.                                                                 |
| [`refuse_foreign_home`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.refuse_foreign_home)([home, euid])           | As root, a `ValueError` (a refusal) unless `home` (default `HOME`) is root's own home.                                                                                                        |
| [`refuse_steerable_path`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.refuse_steerable_path)(path)                 | A `ValueError` (a refusal) when a user other than root could change where a write to `path` lands.                                                                                            |
| [`refuse_steerable_units`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.refuse_steerable_units)(paths, \*[, euid])   | As root (`euid()`, default [`effective_uid()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.effective_uid), is 0), [`refuse_steerable_path()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.refuse_steerable_path) each of `paths`. |
| [`systemd_exec`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.systemd_exec)(argv)                          | The value of `ExecStart` that runs `argv` as it is.                                                                                                                                           |

### hatchway.jobs.effective_uid()

This process’s effective user id (-1 where there is none, as on Windows).

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### hatchway.jobs.launchd_plist(label, argv, \*\*keys)

The launchd agent `label` that runs `argv` (no shell), with `keys` as launchd names them.

```pycon
>>> print(launchd_plist("a.b", ["/bin/x", "R&D"], RunAtLoad=True, StartInterval=5))
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>a.b</string>
  <key>ProgramArguments</key><array><string>/bin/x</string><string>R&amp;D</string></array>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>5</integer>
</dict></plist>
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.jobs.load_user_job(name, units, \*, unit='', restart=False, platform=None, run=<function run>, which=<function which>, uid=<built-in function getuid>, euid=None)

Write `units` (path -> text, each replaced atomically, mode 0600) and load the job; say
how, or `None` when nothing here can.

On macOS the first path is the launchd plist: any old job of that label is booted out, then
the plist is bootstrapped into `gui/<uid>`. Elsewhere, with `systemctl` on the path, the
user manager reloads and `unit` (the service or timer to start, default `<name>.service`)
is enabled; `restart=True` restarts it instead of `enable --now`, for a unit that may
already be running with the old text. Returns `launchd gui/<uid>/<name>` or
`systemd --user <unit>`; `None` (files written, nothing loaded) without launchd or systemd.

As root (`euid()`, default [`effective_uid()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.effective_uid), is 0), a unit is written only where no other user can steer the write
([`refuse_steerable_path()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.refuse_steerable_path)): `sudo` without `-H` keeps the invoker’s `HOME`, and a
link they plant there would make root overwrite its target. A unit that cannot be written
is a [`UnitNotWritten`](_autosummary/hatchway.config.html.md#hatchway.config.UnitNotWritten), and nothing is loaded.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.jobs.refuse_foreign_home(home=None, `*`, euid=None)

As root, a `ValueError` (a refusal) unless `home` (default `HOME`) is root’s own home.

For what runs as root from a user’s `HOME` rather than writing one file there: whenthen
keeps its store under it, so a user who owns it could change the command root runs
(`sudo` without `-H` keeps the invoker’s `HOME`).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.jobs.refuse_steerable_path(path)

A `ValueError` (a refusal) when a user other than root could change where a write to `path` lands.

Every folder from `/` down to `path`, as written and as its links resolve, and
`path` itself when it exists, must be root’s. A folder that exists may be writable by
others only with the sticky bit (which keeps them from renaming what root made there);
but the folder in which a missing part would be made must not be writable by others at
all, sticky or not, or another user could make that part first (a link, between this
check and the write).

It trusts what `lstat` reports: an access control list (macOS `chmod +a`) that lets
another user write a folder, or a FUSE mount with `allow_other` that reports uid 0, is
not seen. Run as root only on a home whose folders carry neither.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.jobs.refuse_steerable_units(paths, `*`, euid=None)

As root (`euid()`, default [`effective_uid()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.effective_uid), is 0), [`refuse_steerable_path()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.refuse_steerable_path) each of `paths`.

The one check every root write or removal of a job file goes through: the tunnel’s
install (before its dry run) and removal, the snapshot timer’s install, and
[`load_user_job()`](_autosummary/hatchway.jobs.html.md#hatchway.jobs.load_user_job) itself.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.jobs.systemd_exec(argv)

The value of `ExecStart` that runs `argv` as it is.

In the program’s own path systemd substitutes no `$`, so there it stays single.

```pycon
>>> systemd_exec(["/opt/a$b/x", "--name", "50% of $HOME"])
'/opt/a$b/x --name "50%% of $$HOME"'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)


# _autosummary/hatchway.mcp.html.md

# hatchway.mcp

The second transport: a profile served as MCP tools, one tool per rule.

The SSH gate is the way in for an agent that can open SSH. An agent that speaks MCP but
cannot (a claude.ai custom connector, Claude Desktop, another machine’s MCP client) gets
the same allowlist here: each rule of the profile becomes one tool whose parameters are
the rule’s flags and names, and every call is turned back into the request words and
handed to a *runner*, which takes it through the gate. So the same `decide()`, the same
log, the same gated classes, the same one-call-at-a-time lock, whichever way it arrived.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"rule": [{"match": ["crowsnest", "triage"],
...     "argv": ["crowsnest", "triage"], "flags": ["-q", "--quiet"]}]})
>>> calls = []
>>> tools = mk_tools(p, runner=lambda req: calls.append(req) or Result(0, "ok", ""))
>>> [t.__name__ for t in tools]
['crowsnest_triage']
>>> tools[0](quiet=True)
'ok'
>>> calls
['crowsnest triage --quiet']
```

The runner is the seam. [`local_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.local_runner) (the default) runs the gate on this machine;
[`ssh_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.ssh_runner) sends the request over SSH to a key whose forced command is the gate,
which is how a process running as its own account reaches a machine’s tools without
holding any of their credentials. Building the server needs `fastmcp`
(`pip install 'hatchway[mcp]'`); nothing else in hatchway imports it.

### Module Attributes

| [`DFLT_MAX_CHARS`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.DFLT_MAX_CHARS)         | how many characters of a command's output one tool call returns; the rest is paged                                                                                                                                                                                                                                                                                              |
|-------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`DFLT_TAG_WORDS`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.DFLT_TAG_WORDS)         | The words a tagged server's instructions offer for a client's tool search ([`tagged()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.tagged)).                                                                                                                                                                                                                                          |
| [`DFLT_CLASSES`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.DFLT_CLASSES)           | reading only                                                                                                                                                                                                                                                                                                                                                                    |
| [`REFUSED`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.REFUSED)                | the gate's exit statuses a runner may see                                                                                                                                                                                                                                                                                                                                       |
| [`BUSY`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.BUSY)                   | the gate's exit statuses a runner may see                                                                                                                                                                                                                                                                                                                                       |
| [`GATE_MARGIN_S`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.GATE_MARGIN_S)          | a queued call's wait (`busy_wait`), the command's own timeout, and a margin.                                                                                                                                                                                                                                                                                                    |
| [`VIA_ENV`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.VIA_ENV)                | set by [`local_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd's).                                                                                                                                                                                                                                         |
| [`CLIENT_ENV`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.CLIENT_ENV)             | set by [`local_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd's).                                                                                                                                                                                                                                         |
| [`CONFIRM_VALUE_CHARS`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.CONFIRM_VALUE_CHARS)    | How much of each value, and of the whole question, a confirmer is shown.                                                                                                                                                                                                                                                                                                        |
| [`CONFIRM_QUESTION_CHARS`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.CONFIRM_QUESTION_CHARS) | How much of each value, and of the whole question, a confirmer is shown.                                                                                                                                                                                                                                                                                                        |
| [`BUSY_LINE`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.BUSY_LINE)              | it ran nothing.                                                                                                                                                                                                                                                                                                                                                                 |
| [`GATE_END_S`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.GATE_END_S)             | to stop its command and take it in (at most twice `hatchway.gate.KILLED_WAIT_S`), and a margin.                                                                                                                                                                                                                                                                                 |
| [`COMPOSITE_ATTR`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.COMPOSITE_ATTR)         | the attribute that marks a runner as more than one machine (see `_composite()`).                                                                                                                                                                                                                                                                                                |
| [`IN_SESSION`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.IN_SESSION)             | the command may have run.                                                                                                                                                                                                                                                                                                                                                       |
| [`NOT_REACHED`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.NOT_REACHED)            | What ssh says when it did not reach the far side at all.                                                                                                                                                                                                                                                                                                                        |
| [`DFLT_FAN_OUT_DEADLINE`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.DFLT_FAN_OUT_DEADLINE)  | how long one machine of a [`fan_out()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.fan_out) may take before it is named as not answering                                                                                                                                                                                                                                               |
| [`DFLT_FAN_OUT_TTL`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.DFLT_FAN_OUT_TTL)       | how long a merged answer is reused for the same request, so its pages hold still                                                                                                                                                                                                                                                                                                |
| [`LATE`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.LATE)                   | the exit status of a part that missed its deadline (the far side may still be running)                                                                                                                                                                                                                                                                                          |
| [`RESERVED_STATUSES`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.RESERVED_STATUSES)      | exit statuses that already mean something on the way to a machine, never a command's own "not here": ok, a part that raised or failed (1), a usage error (2, as argparse exits on a machine running another version), busy, late or timed out, refused, a command that is not installed (127, as the gate says), a command that ended as ssh does (254, the same), unreachable. |

### Functions

| [`annotations_of`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.annotations_of)(tool, profile)                     | The MCP annotations a client sees for `tool`: `readOnlyHint` for a rule of class `read`, and for any other class `destructiveHint` from that class's `destructive` key (default true, as MCP assumes for a tool that is not read-only).                                                                                                       |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`client_label`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.client_label)()                                    | Who the MCP client is, for the log: its authenticated OAuth client id when the server has one (`auth=`), else what it *claims* (its request's client id) and its user agent, as `claimed:` and `ua:` so a reader knows which is which.                                                                                                        |
| [`confirm_question`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.confirm_question)(rule, words)                     | What a person is asked to approve: the rule's class and the whole call, each word shell-quoted (so `"a b"` is one argument and a value cannot pose as the end of the question), printable only and cut to [`CONFIRM_VALUE_CHARS`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.CONFIRM_VALUE_CHARS) with the cut said.                                             |
| [`confirmation_refusal`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.confirmation_refusal)(rule, profile, words, \*)    | Why a `mcp = "confirm"` call may not go ahead, or `None` (not a confirm class, or a person said yes).                                                                                                                                                                                                                                         |
| [`fan_out`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.fan_out)(runners, \*[, label, is_down, ...])       | Ask every runner at once and merge their answers, each part labelled with its name.                                                                                                                                                                                                                                                           |
| [`first_to_accept`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.first_to_accept)(runners, \*, none_status[, ...])  | For reads only: ask every runner at once and answer with the first exit 0, as soon as it comes (a record only one machine holds: which one does not matter to the caller).                                                                                                                                                                    |
| [`local_runner`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.local_runner)(\*[, agent, profile, timeout, ...])  | Run each request through `hatchway gate` on this machine, as this user.                                                                                                                                                                                                                                                                       |
| [`mcp_mode`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mcp_mode)(rule, profile, \*[, default])            | How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`, `flag` or `off`; `default` (the machine's `[mcp] default`) when its class says nothing.                                                                                                                                                                           |
| [`mcp_refusal`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mcp_refusal)(rule, profile, \*, flags_present)     | Why `rule` may not be called over MCP now, or `None` when it may.                                                                                                                                                                                                                                                                             |
| [`mk_server`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_server)([profile, runner, settings, ...])       | A `FastMCP` server over `profile`'s rules.                                                                                                                                                                                                                                                                                                    |
| [`mk_tool`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tool)(rule, \*, runner[, max_chars, tz, ...])   | One callable for `rule`, with a real signature, so any MCP host can type it.                                                                                                                                                                                                                                                                  |
| [`mk_tools`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools)(profile, \*, runner[, classes, ...])     | The tools for every rule of `profile` in one of `classes`, in profile order.                                                                                                                                                                                                                                                                  |
| [`pinned_ssh`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.pinned_ssh)(known_hosts, \*[, port])               | The `ssh` command a server-side connector reaches a gate with: no prompt, the far host's key checked strictly against `known_hosts` (pinned by whoever provisioned the connector, never learned on first use), and a far end that accepts then stalls dropped in about ten seconds rather than at the request's timeout.                      |
| [`pinned_ssh_runner`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.pinned_ssh_runner)(destination, \*, identity, ...) | [`ssh_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.ssh_runner) over [`pinned_ssh()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.pinned_ssh): how a connector on a server reaches a machine's gate (directly, or through the reverse tunnel the machine keeps to the server, `port` being the tunnel's end) with a key confined there to `hatchway gate`. |
| [`probe_then_send`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.probe_then_send)(runners, \*, probe, ...[, ...])   | For a request exactly one machine may carry out (it changes something): ask every machine the read-only `probe(request)` at once (exit 0: "it is here"), then send the request to the one that said yes, and to no other.                                                                                                                     |
| [`routed_runner`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.routed_runner)(default, routes)                    | Send a request to the runner of the longest leading words it matches in `routes`.                                                                                                                                                                                                                                                             |
| [`ssh_runner`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.ssh_runner)(destination, \*[, identity, ssh, ...]) | Send each request over SSH to `destination`, whose key's forced command is the gate.                                                                                                                                                                                                                                                          |
| [`tag_lines`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.tag_lines)(name, text)                             | Every non-blank line of `text` prefixed with `[name]`, so merged rows say whose they are.                                                                                                                                                                                                                                                     |
| [`tagged`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.tagged)(tag, instructions, tools, \*[, words])     | `instructions` and `tools` marked with the connector's name `tag`.                                                                                                                                                                                                                                                                            |
| [`tool_name`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.tool_name)(rule)                                   | The MCP name of a rule: its `tool` key, else its words joined by underscores.                                                                                                                                                                                                                                                                 |
| [`unreachable`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.unreachable)(result)                               | Whether `result` is ssh failing to connect, as opposed to the far side answering.                                                                                                                                                                                                                                                             |
| [`with_fallback`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.with_fallback)(primary, fallback, \*[, note, ...]) | `primary`, unless it could not be reached; then `fallback`, with `note` first.                                                                                                                                                                                                                                                                |

### Classes

| [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)(status, out, err)   | What came back from the gate: its exit status, standard output and error.   |
|-----------------------------------------------------------------------------|-----------------------------------------------------------------------------|

### hatchway.mcp.BUSY *= 75*

the gate’s exit statuses a runner may see

### hatchway.mcp.BUSY_LINE *= 'hatchway: busy:'*

it ran nothing.

* **Type:**
  How the gate’s own “busy” starts (`hatchway.gate.gate()`)

### hatchway.mcp.CLIENT_ENV *= 'HATCHWAY_CLIENT'*

set by
[`local_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd’s).

* **Type:**
  What the gate’s log line learns about a call that came over MCP

### hatchway.mcp.COMPOSITE_ATTR *= 'hatchway_composite'*

the attribute that marks a runner as more than one machine (see `_composite()`).
A third-party composite sets it to `True` on its runner; a wrapper that hides a
composite must copy it (`functools.wraps` does), or the check does not see it.
One machine reached two ways (`with_fallback` on one host) may set it to `False`.

### hatchway.mcp.CONFIRM_QUESTION_CHARS *= 400*

How much of each value, and of the whole question, a confirmer is shown.

### hatchway.mcp.CONFIRM_VALUE_CHARS *= 60*

How much of each value, and of the whole question, a confirmer is shown.

### hatchway.mcp.DFLT_CLASSES *= ('read',)*

reading only

* **Type:**
  the classes served by default

### hatchway.mcp.DFLT_FAN_OUT_DEADLINE *= 25.0*

how long one machine of a [`fan_out()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.fan_out) may take before it is named as not answering

### hatchway.mcp.DFLT_FAN_OUT_TTL *= 30.0*

how long a merged answer is reused for the same request, so its pages hold still

### hatchway.mcp.DFLT_MAX_CHARS *= 6000*

how many characters of a command’s output one tool call returns; the rest is paged

### hatchway.mcp.DFLT_TAG_WORDS *= ('session', 'repo', 'issue', 'reminder', 'pile', 'handoff', 'message')*

The words a tagged server’s instructions offer for a client’s tool search ([`tagged()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.tagged)).

### hatchway.mcp.GATE_END_S *= 6*

to stop its command and take it in
(at most twice `hatchway.gate.KILLED_WAIT_S`), and a margin.

* **Type:**
  Seconds a gate that is told to end has for it

### hatchway.mcp.GATE_MARGIN_S *= 30*

a queued call’s wait (`busy_wait`), the command’s own
timeout, and a margin. The gate queues a concurrent call, so one retry is plenty.

* **Type:**
  How long a client waits for the gate

### hatchway.mcp.IN_SESSION *= re.compile('client_loop:|read from remote host|timeout, server |connection to \\\\S+ closed')*

the command may have run.
(“Connection to HOST port N timed out” is not one: that is a banner that never came.)
Looked for anywhere: a command’s last line may have no end of its own.

* **Type:**
  What ssh says when a connection that was open is lost

### hatchway.mcp.LATE *= 124*

the exit status of a part that missed its deadline (the far side may still be running)

### hatchway.mcp.NOT_REACHED *= re.compile('ssh: connect\\\\b|ssh: could not resolve |(?:kex|ssh)_exchange_identification|connection (?:closed|reset) by |connection timed out during banner exchange|connection to \\\\S+ port \\\\d+ timed out|banner e)*

What ssh says when it did not reach the far side at all.

### hatchway.mcp.REFUSED *= 126*

the gate’s exit statuses a runner may see

### hatchway.mcp.RESERVED_STATUSES *= frozenset({0, 1, 2, 75, 124, 126, 127, 254, 255})*

exit statuses that already mean something on the way to a machine, never a command’s own
“not here”: ok, a part that raised or failed (1), a usage error (2, as argparse exits on
a machine running another version), busy, late or timed out, refused, a command that is
not installed (127, as the gate says), a command that ended as ssh does (254, the same),
unreachable. It must hold every status the gate
(`run_decision`) and the runners can produce on their own.

### *class* hatchway.mcp.Result(status, out, err)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What came back from the gate: its exit status, standard output and error.

### hatchway.mcp.VIA_ENV *= 'HATCHWAY_VIA'*

set by
[`local_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.local_runner) (a request over SSH carries neither: its environment is sshd’s).

* **Type:**
  What the gate’s log line learns about a call that came over MCP

### hatchway.mcp.annotations_of(tool, profile)

The MCP annotations a client sees for `tool`: `readOnlyHint` for a rule of
class `read`, and for any other class `destructiveHint` from that class’s
`destructive` key (default true, as MCP assumes for a tool that is not read-only).

A client such as claude.ai asks its person before calling a destructive-looking tool,
so a class that only adds (a note, a reminder, an issue held by a publication check)
says `destructive = false`, and the person is asked only for what deserves it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.mcp.client_label()

Who the MCP client is, for the log: its authenticated OAuth client id when the
server has one (`auth=`), else what it *claims* (its request’s client id) and its user
agent, as `claimed:` and `ua:` so a reader knows which is which. Unprintable
characters are dropped here (the label travels in an environment variable).

Best effort: outside a served request (or with a FastMCP that has no such context)
it is `""`. The label is data the client supplied, logged to tell a chat from an
autonomous client when it identifies itself; the gate never decides by it.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.confirm_question(rule, words)

What a person is asked to approve: the rule’s class and the whole call, each word
shell-quoted (so `"a b"` is one argument and a value cannot pose as the end of the
question), printable only and cut to [`CONFIRM_VALUE_CHARS`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.CONFIRM_VALUE_CHARS) with the cut said. The
text bound for stdin is never shown, only its length. Raises `ValueError` when the
call does not fit in [`CONFIRM_QUESTION_CHARS`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.CONFIRM_QUESTION_CHARS): a call is never approved unseen.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"rule": [{"match": ["ol", "done"], "argv": ["ol"]}]})
>>> confirm_question(p.rules[0], ["ol", "done", "--note", "a b" + chr(27), "x/1"])
"Allow (class 'read'): ol done --note 'a b' x/1 ?"
>>> confirm_question(p.rules[0], ["ol", "done", "x" * 70])[-16:]
'...(+10 chars) ?'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.confirmation_refusal(rule, profile, words, `*`, default='on', confirmer=None)

Why a `mcp = "confirm"` call may not go ahead, or `None` (not a confirm class, or a
person said yes). Fails closed: no confirmer wired, a `False` or any answer but `True`,
or a confirmer that raises, all refuse.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
>>> confirmation_refusal(p.rules[0], p, ["x"], confirmer=lambda q: True)
>>> confirmation_refusal(p.rules[0], p, ["x"])[:30]
"class 'w' asks a person at eac"
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.mcp.fan_out(runners, \*, label=<function tag_lines>, is_down=<function unreachable>, deadline=25.0, ttl=30.0, clock=<built-in function monotonic>)

Ask every runner at once and merge their answers, each part labelled with its name.

Where [`with_fallback()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.with_fallback) asks a second machine only when the first is down,
`fan_out` asks all of them, for questions every machine answers about itself (its
own sessions). The parts come back in the order of `runners`, each through
`label` (default [`tag_lines()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.tag_lines)). A part that could not be reached, was refused,
was busy, failed, or took longer than `deadline` seconds does not fail the call: it
is named on a line of its own at the end, so the reader knows whose answer is missing
rather than reading a partial list as whole. A part that answered nothing is named too.

The call fails only when no part answered: then the status is a refusal if any part
refused, else the first part’s that reached its machine, and the error names every part.

The merged answer is reused for `ttl` seconds for the same request, so a long answer
read page by page (`offset`) does not shift under the reader. `ttl=0` turns it off.
Only use `fan_out` for reads: a request that changes something must go to one runner.

```pycon
>>> up = lambda r: Result(0, "busy  a\n", "")
>>> down = lambda r: Result(UNREACHABLE, "", "ssh: connect to host x: Operation timed out")
>>> print(fan_out({"mac": down, "tw": up})("crowsnest roster").out, end="")
[tw] busy  a
[mac] (did not answer: ssh: connect to host x: Operation timed out)
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]

### hatchway.mcp.first_to_accept(runners, \*, none_status, is_none=None, is_down=<function unreachable>, is_refusal=<function \_is_refusal>, deadline=25.0)

For reads only: ask every runner at once and answer with the first exit 0, as soon as
it comes (a record only one machine holds: which one does not matter to the caller).

When none accepts, one answer names each machine and why (its own last line: “not here”
for `none_status`, the command’s exit status for “I do not have it”). Its status is
`none_status` only when every machine said so; [`LATE`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.LATE) when a part may still be
running (it outranks a refusal: the record may be on that machine); a refusal when any part
refused; else `UNREACHABLE` when every other part
was down, or the first failing part’s own status: never `none_status`, since a machine
that could not answer may be the one that has it. Each runner must be one machine: a
[`fan_out()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.fan_out), [`with_fallback()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.with_fallback) or [`routed_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.routed_runner) (whose status may hide a part
that was down) is refused when this is built
(a wrapper must keep the mark: [`COMPOSITE_ATTR`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.COMPOSITE_ATTR)).
`none_status` must be the command’s own ([`RESERVED_STATUSES`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.RESERVED_STATUSES) are refused). Every
machine runs the request, so never use it for one that changes something
([`probe_then_send()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.probe_then_send)); a part past `deadline` is not waited for, but keeps running.

```pycon
>>> here = lambda r: Result(0, "found", "")
>>> gone = lambda r: Result(3, "", "no job x on this machine")
>>> first_to_accept({"a": gone, "b": here}, none_status=3)("job x").out
'found'
>>> r = first_to_accept({"a": gone, "b": gone}, none_status=3)("job x")
>>> print(r.status, r.err, end="")
3 No machine took it:
[a] no job x on this machine
[b] no job x on this machine
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]

### hatchway.mcp.local_runner(`*`, agent='mcp', profile=None, timeout=None, busy_retries=1)

Run each request through `hatchway gate` on this machine, as this user.

A subprocess rather than a function call, so the gate’s lock, log and timeout behave
exactly as they do behind sshd.

`timeout` left out: this machine’s `busy_wait` plus its command `timeout` plus a
margin, read at each call as the gate reads them. A call that takes longer is ended, and
the command it started with it.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]

### hatchway.mcp.mcp_mode(rule, profile, `*`, default='on')

How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`,
`flag` or `off`; `default` (the machine’s `[mcp] default`) when its class says nothing.

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
>>> mcp_mode(p.rules[0], p)
'confirm'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.mcp_refusal(rule, profile, `*`, flags_present, default='on')

Why `rule` may not be called over MCP now, or `None` when it may.

A connector call can come from an autonomous client (a proactive agent app, a scheduled
task) with nobody watching, so a class that is not `read` is reachable over MCP only
as its `[classes.NAME] mcp` says (`default`, the machine’s `[mcp] default`, when it
says nothing; `on` until an operator sets `flag`): `flag` while the file
`allow-mcp-NAME` exists in the config folder, `on` always, `off` never. This is
on top of the gate’s own `requires_flag`, and it is read at each call, so removing
the file switches the class off without restarting the server. A flag file is a
standing switch an operator sets, not a confirmation of each call. `flags_present`
is a set of flag file names, read only under `flag` (a string raises `TypeError`,
[`flag_names()`](_autosummary/hatchway.policy.html.md#hatchway.policy.flag_names)).

```pycon
>>> from hatchway.policy import Profile
>>> p = Profile.from_dict({"rule": [{"match": ["x"], "argv": ["x"], "class": "w"}], "classes": {"w": {}}})
>>> mcp_refusal(p.rules[0], p, flags_present=frozenset())
>>> mcp_refusal(p.rules[0], p, flags_present=frozenset(), default="flag")[:25]
"class 'w' is not served o"
>>> mcp_refusal(p.rules[0], p, flags_present=frozenset({"allow-mcp-w"}), default="flag")
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.mcp.mk_server(profile=None, `*`, runner=None, settings=None, classes=None, max_chars=6000, name=None, instructions=None, tag=None, tag_words=('session', 'repo', 'issue', 'reminder', 'pile', 'handoff', 'message'), timezone=None, confirmer=None, \*\*server_kwargs)

A `FastMCP` server over `profile`’s rules.

`runner` defaults to [`local_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.local_runner) with the same profile. `server_kwargs`
go to `FastMCP` (`auth=`, `middleware=`): authentication belongs to whoever
serves this over a network, not to hatchway.

`timezone` (else `$HATCHWAY_TZ`): the reader’s zone, an IANA name; every UTC-marked
time in an answer is shown in it, with the zone named ([`hatchway.clock`](_autosummary/hatchway.clock.html.md#module-hatchway.clock)).

`confirmer`: asked at each call of a class whose mode is `confirm` (see
[`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools)); left out, such a class refuses every call.

`tag` is the name the client knows this connector by. When given, every tool’s
description starts with it and the instructions say to search for it
([`tagged()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.tagged)): a client that holds many tools offers some only through a tool
search, which then finds all of these by one word. `tag_words` are the example words
the instructions offer for that search; give your own when the default ones name tools
this server does not have.

### hatchway.mcp.mk_tool(rule, `*`, runner, max_chars=6000, tz=None, refuse=None, confirm=None, rule_for=None, mode='')

One callable for `rule`, with a real signature, so any MCP host can type it.

`tz` (an IANA name): UTC-marked times in its answers are shown in that zone, named
([`hatchway.clock.localize()`](_autosummary/hatchway.clock.html.md#hatchway.clock.localize)), so a reader does not compare UTC with their clock.

`refuse(rule)` is asked at every call: a reason (the tool answers `refused: ...`,
nothing runs) or `None`. [`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools) fills it with [`mcp_refusal()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mcp_refusal).

`confirm(rule, words)` is asked at every call once the request words are built, and
answers like `refuse` ([`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools) fills it with [`confirmation_refusal()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.confirmation_refusal)).

`rule_for(words)` is the rule the gate will pick for the request ([`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools)
fills it with the profile’s `rule_for`): a call it decides with another rule is
refused, since the tool’s positional values could otherwise spell a longer rule (a read
tool’s `["close", "5"]` running `gh issue close`) whose class is not served here.
The deciding gate checks the same with its own profile: the call carries `rule.match`
to the runner (`_EXPECT`), which hands it to the gate.

`mode` (the MCP mode this tool serves the rule in, [`mcp_mode()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mcp_mode) on this machine;
[`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools) fills it) travels the same way and the gate refuses a request its own
profile and `[mcp] default` would reach in another mode. `""`: not sent.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)

### hatchway.mcp.mk_tools(profile, `*`, runner, classes=None, max_chars=6000, tz=None, flags_present=None, default_mode=None, confirmer=None)

The tools for every rule of `profile` in one of `classes`, in profile order.

`classes` left out: the profile’s own `serve` classes, else reading only.

A class left out is not offered at all; one offered is still decided by the gate,
so a gated class whose flag is absent answers “refused” rather than running.

A class that is not `read` is also refused here when its profile table says
`mcp = "flag"` (or the machine’s `[mcp] default` does) and no file `allow-mcp-NAME`
exists ([`mcp_refusal()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mcp_refusal)). `flags_present` (`() -> set of flag file names`, called
per call) and `default_mode` default to this machine’s settings. [`mk_tool()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tool) alone
is the unguarded primitive: build tools with this function.

A class whose mode is `confirm` asks `confirmer(question) -> bool` at each call (the
seam for MCP elicitation or any out-of-band approval); with none wired, or when it says
anything but `True` or raises, the call is refused ([`confirmation_refusal()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.confirmation_refusal)).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)]

### hatchway.mcp.pinned_ssh(known_hosts, `*`, port=None)

The `ssh` command a server-side connector reaches a gate with: no prompt, the far
host’s key checked strictly against `known_hosts` (pinned by whoever provisioned the
connector, never learned on first use), and a far end that accepts then stalls dropped
in about ten seconds rather than at the request’s timeout. `port`: a tunnel’s local end.

```pycon
>>> pinned_ssh("/k/known_hosts", port=2222)[-4:]
('-p', '2222', '-o', 'StrictHostKeyChecking=yes')
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.mcp.pinned_ssh_runner(destination, `*`, identity, known_hosts, port=None, \*\*kwargs)

[`ssh_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.ssh_runner) over [`pinned_ssh()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.pinned_ssh): how a connector on a server reaches a
machine’s gate (directly, or through the reverse tunnel the machine keeps to the server,
`port` being the tunnel’s end) with a key confined there to `hatchway gate`.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]

### hatchway.mcp.probe_then_send(runners, \*, probe, probe_match, none_status, is_none=None, is_down=<function unreachable>, is_refusal=<function \_is_refusal>, confirms=None, ambiguous_status=126, probe_deadline=25.0, send_deadline=None, probe_class=None, profile, classes=None, flags_present=None, default_mode=None)

For a request exactly one machine may carry out (it changes something): ask every
machine the read-only `probe(request)` at once (exit 0: “it is here”), then send the
request to the one that said yes, and to no other.

`probe_match` is the `match` of the rule of `profile` (the server’s, as given to
[`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools)) that serves the probe, and `profile` says its class (`probe_class`
may only repeat it). That class must be one the server offers (`classes`, as
[`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools) takes them: the profile’s `serve` classes, else reading only), or this
is refused when built. Pass the same `classes` as to [`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools): this checks the
operator’s own wiring, it cannot see what the server was given. At each call, before any
machine is asked, the probe is checked as a tool’s own call is: its words must be decided
by that rule (not a longer one), and its class must be served over MCP ([`mcp_refusal()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mcp_refusal), with `flags_present` and
`default_mode` as [`mk_tools()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.mk_tools) takes them); a class served by `confirm` or `off`
is refused when this is built. The probe then goes out expecting that rule, class and mode,
so a gate that receives them (a local runner, or `ssh_runner(mark=True)`; unmarked,
nothing travels) refuses it when it would decide it otherwise; the request itself keeps
the caller’s expected rule. `none_status` is the probe command’s own “not here”
([`RESERVED_STATUSES`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.RESERVED_STATUSES) are refused when this is built); `is_none(answer)` can ask
for more than the status (say, the command’s own words on stderr). Each runner must be
one machine: a [`fan_out()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.fan_out), [`with_fallback()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.with_fallback) or [`routed_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.routed_runner) part may hide
a machine it could not reach, so it is refused when this is built
(a wrapper must keep the mark: [`COMPOSITE_ATTR`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.COMPOSITE_ATTR)). Build the probe from the same
words the request names, or check the yes with `confirms`.

The probe and the checks (`confirms`, `is_none`, `is_down`, `is_refusal`, and
`flags_present`) are the operator’s: one that raises answers with a refusal naming only
the exception’s type, never its message, which goes to no log either.

Sent only when exactly one machine said yes and every other one was checked (it said
`none_status`): a machine that could not be checked (down, late, refused, failed, or a
yes `confirms(request, answer)` rejects) may be the one, so a single yes beside it is
not enough. Otherwise nothing is sent and the answer names each machine and why:
several yeses or a single yes beside an unchecked machine is `ambiguous_status`
(default a refusal: the caller must narrow the request, say by naming the machine
through [`routed_runner()`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.routed_runner)); no yes is `none_status`, or a refusal when every
machine refused. With no yes and a machine that could not be checked, the status says
which way ([`LATE`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.LATE), `UNREACHABLE` or its own failure), never `none_status`.
The send waits for its runner, whose own timeout applies; a `send_deadline` answers
[`LATE`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.LATE) after that many seconds instead, with a note that it may still run there
(it is not stopped), so the caller does not repeat it blindly. The target may move between the probe and the send: the send then fails with
the command’s own error.

```pycon
>>> from hatchway.policy import Profile
>>> has = Profile.from_dict({"rule": [{"match": ["has"], "argv": ["true"], "max_positional": 1}]})
>>> sent = []
>>> def machine(name, has):
...     def run(request):
...         if request.startswith("has "):
...             return Result(0 if has else 3, "", "" if has else "not here")
...         sent.append(name)
...         return Result(0, f"done on {name}", "")
...     return run
>>> send = probe_then_send({"a": machine("a", False), "b": machine("b", True)},
...                        probe=lambda r: "has " + r.split(maxsplit=1)[1],
...                        probe_match=["has"], none_status=3, profile=has)
>>> send("tell x").out, sent
('done on b', ['b'])
>>> both = probe_then_send({"a": machine("a", True), "b": machine("b", True)},
...                        probe=lambda r: "has x", probe_match=["has"], none_status=3,
...                        profile=has)
>>> r = both("tell x"); r.status, r.err.splitlines()[0], sent
(126, 'Nothing was sent: more than one machine said yes:', ['b'])
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]

### hatchway.mcp.routed_runner(default, routes)

Send a request to the runner of the longest leading words it matches in `routes`.

A key is one word or several separated by spaces; the longest key that the request’s
first words match wins, else `default`. So one server can answer about sessions from
every machine and about one store from one: `routed_runner(server, {"crowsnest":
fan_out(...), "crowsnest intent": server})`.

```pycon
>>> run = routed_runner(lambda r: "default", {"a": lambda r: "a", "a b": lambda r: "a b"})
>>> run("a b c"), run("a c"), run("ab"), run("z")
('a b', 'a', 'default', 'default')
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]

### hatchway.mcp.ssh_runner(destination, `*`, identity=None, ssh=('ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8'), timeout=180, busy_retries=1, mark=False)

Send each request over SSH to `destination`, whose key’s forced command is the gate.

The request travels as the remote command, which sshd hands to the forced command as
`$SSH_ORIGINAL_COMMAND`; it is never run by a remote shell.

`mark=True` leads the request with a marker word (`hatchway.gate.mark_request()`)
carrying `via` and the sanitised `client` of the call, so the far gate logs them (as
`relayed_client`: over SSH a label is only claimed), and the `match` of the rule the
tool was built from, so the far gate refuses a request its own profile would decide with
another rule (a longer rule only the far profile has). The label is data, never a
decision input; the rule can only refuse. Unmarked, the far gate checks none of this
(the rule, its class, its MCP mode): over SSH they travel only in the marker. Off by
default: a far gate older than the marker does not know the word and would refuse every
request, so turn it on once the far side is updated (a gate with the marker but older
than its rule part logs the rule as part of the label and does not check it).

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]

### hatchway.mcp.tag_lines(name, text)

Every non-blank line of `text` prefixed with `[name]`, so merged rows say whose they are.

```pycon
>>> print(tag_lines("tw", "busy  a\n\nidle  b"), end="")
[tw] busy  a

[tw] idle  b
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.tagged(tag, instructions, tools, `*`, words=('session', 'repo', 'issue', 'reminder', 'pile', 'handoff', 'message'))

`instructions` and `tools` marked with the connector’s name `tag`.

Each tool’s description starts with `"<tag>: "`, and the instructions end with how
to find a tool the client has not loaded: search its tools for `tag` and a word.
`words` are the words offered. Name what this server has: a word it lacks sends the
client’s search to some other connector’s tools.

```pycon
>>> def f(): "Read one file."
>>> text, (g,) = tagged("Fleet", "Tools.", [f])
>>> g.__doc__
'Fleet: Read one file.'
>>> text.endswith("(session, repo, issue, reminder, pile, handoff, message).")
True
>>> tagged("Voice", "", [], words=["style", "note"])[0].endswith("(style, note).")
True
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)]]

### hatchway.mcp.tool_name(rule)

The MCP name of a rule: its `tool` key, else its words joined by underscores.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.mcp.unreachable(result)

Whether `result` is ssh failing to connect, as opposed to the far side answering.

Only then is it safe to ask someone else: the request never reached the gate, so it
ran nowhere. A timeout is not that (the command may have run), and neither is a
connection lost once it was open. One case cannot be told apart: a connection reset while
ssh writes to it, which it reports in the words of a reset before the login. So a fallback
is for reads; a request that changes something goes to one machine. A gate never answers 255 for its command
(`hatchway.gate.COMMAND_SAID_255`); one older than that may, and if its command’s
own ssh printed one of these lines, the request is taken for one that ran nowhere: update
every gate before the server that asks them.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.mcp.with_fallback(primary, fallback, \*, note="(the first machine did not answer; this is the fallback's view)\\n", is_down=<function unreachable>)

`primary`, unless it could not be reached; then `fallback`, with `note` first.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Result`](_autosummary/hatchway.mcp.html.md#hatchway.mcp.Result)]


# _autosummary/hatchway.policy.html.md

# hatchway.policy

The allowlist: which command lines an outside agent may run, decided without running anything.

A *profile* is data (a TOML file) listing *rules*. A rule names the words the agent
sends (`match`), what actually runs (`argv`), and exactly which extra flags and
positional arguments it may add. Everything not described is refused. Deciding is a
pure function of the request string, the profile and a little context (which flag
files exist, which directories dispatch may use), so it is tested without a shell.

```pycon
>>> profile = Profile.from_dict({
...     "rule": [
...         {"match": ["crowsnest", "triage"], "argv": ["crowsnest", "triage", "-a"],
...          "flags": ["-q", "--json"]},
...     ]
... })
>>> decide("crowsnest triage -q", profile).argv
('crowsnest', 'triage', '-a', '-q')
>>> decide("crowsnest triage; rm -rf ~", profile).allowed
False
```

### Module Attributes

| [`MAX_REQUEST_CHARS`](_autosummary/hatchway.policy.html.md#hatchway.policy.MAX_REQUEST_CHARS)   | the whole request, less the text of a rule's `stdin` flag.                                                                                                                                                                                                                                                                                                                                              |
|----------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`MAX_STDIN_CHARS`](_autosummary/hatchway.policy.html.md#hatchway.policy.MAX_STDIN_CHARS)     | it never becomes an argument of the command.                                                                                                                                                                                                                                                                                                                                                            |
| [`MAX_REQUEST_BYTES`](_autosummary/hatchway.policy.html.md#hatchway.policy.MAX_REQUEST_BYTES)   | The longest request in bytes, quoted and encoded as it is sent.                                                                                                                                                                                                                                                                                                                                         |
| [`PROFILE_KEYS`](_autosummary/hatchway.policy.html.md#hatchway.policy.PROFILE_KEYS)        | The keys each table of a profile may carry.                                                                                                                                                                                                                                                                                                                                                             |
| [`EXTENDING_KEYS`](_autosummary/hatchway.policy.html.md#hatchway.policy.EXTENDING_KEYS)      | The keys only a profile *file* carries, resolved away before the profile is built.                                                                                                                                                                                                                                                                                                                      |
| [`NARROW_KEYS`](_autosummary/hatchway.policy.html.md#hatchway.policy.NARROW_KEYS)         | the rule it names and the two kinds of pattern.                                                                                                                                                                                                                                                                                                                                                         |
| [`MCP_MODES`](_autosummary/hatchway.policy.html.md#hatchway.policy.MCP_MODES)           | How a class that is not `read` may be reached over MCP (`[classes.NAME] mcp = ...`): `flag` (the default: only while the file `allow-mcp-NAME` exists in the config folder), `on` (the profile says the class is safe without anyone present: reversible, audited), `confirm` (asked of a person at each call, through an injected confirmer: fails closed when none is wired), `off` (never over MCP). |

### Functions

| [`decide`](_autosummary/hatchway.policy.html.md#hatchway.policy.decide)(request, profile, \*[, flags_present, ...])   | Decide what to do with `request` (the agent's command line, as SSH hands it).                                                                                       |
|-------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`describe`](_autosummary/hatchway.policy.html.md#hatchway.policy.describe)(profile)                                    | One line per rule, for the `help` answer an agent gets.                                                                                                             |
| [`duplicate_flag_names`](_autosummary/hatchway.policy.html.md#hatchway.policy.duplicate_flag_names)(flags, value_flags)             | The first name that appears twice among a rule's `flags` and its value flags' names, else ''.                                                                       |
| [`effective_mcp_mode`](_autosummary/hatchway.policy.html.md#hatchway.policy.effective_mcp_mode)(rule, profile, \*[, default])     | How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`, `flag` or `off`; `default` (the machine's `[mcp] default`) when its class says nothing. |
| [`flag_names`](_autosummary/hatchway.policy.html.md#hatchway.policy.flag_names)(flags)                                    | The flag file names in `flags`, as one set: the one reading every check of a flag uses.                                                                             |
| [`fullmatches`](_autosummary/hatchway.policy.html.md#hatchway.policy.fullmatches)(pattern, value[, also])                  | Whether `value` fullmatches `pattern` and every pattern of `also` (the narrowings).                                                                                 |
| [`is_match`](_autosummary/hatchway.policy.html.md#hatchway.policy.is_match)(match)                                      | Whether `match` is what a rule's `match` must be: a non-empty list of non-empty strings.                                                                            |
| [`profile_parts`](_autosummary/hatchway.policy.html.md#hatchway.policy.profile_parts)(d, \*[, name])                         | The fields of a [`Profile`](_autosummary/hatchway.policy.html.md#hatchway.policy.Profile) read from one table, each checked for its keys and type.                                   |
| [`refuse_unknown_keys`](_autosummary/hatchway.policy.html.md#hatchway.policy.refuse_unknown_keys)(d, known, where)                 | A `ValueError` naming `where` and the first key of `d` that `known` lacks, if any.                                                                                  |
| [`repeated_matches`](_autosummary/hatchway.policy.html.md#hatchway.policy.repeated_matches)(matches)                            | Each `match` that appears more than once, in the order of its second appearance.                                                                                    |
| [`str_list`](_autosummary/hatchway.policy.html.md#hatchway.policy.str_list)(value, where[, what])                       | `value` as a tuple when it is a list of strings, else a `ValueError` naming `where`.                                                                                |
| [`tables`](_autosummary/hatchway.policy.html.md#hatchway.policy.tables)(d, key, where)                                | `d[key]` when it is a list of tables (a bare table or string is refused).                                                                                           |
| [`tool_name`](_autosummary/hatchway.policy.html.md#hatchway.policy.tool_name)(tool, match)                               | The name a rule is served under: its `tool` key, else its words joined by underscores.                                                                              |

### Classes

| [`Decision`](_autosummary/hatchway.policy.html.md#hatchway.policy.Decision)(allowed, request[, reason, rule, ...])   | What the gate does with a request: run `argv`, print `path`, or refuse.                                                |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------|
| [`Profile`](_autosummary/hatchway.policy.html.md#hatchway.policy.Profile)(rules[, classes, name, snapshot, ...])    | A named set of rules plus the gating of their classes.                                                                 |
| [`Rule`](_autosummary/hatchway.policy.html.md#hatchway.policy.Rule)(match[, argv, kind, klass, flags, ...])      | One allowed command shape.                                                                                             |
| [`ValueFlag`](_autosummary/hatchway.policy.html.md#hatchway.policy.ValueFlag)(names[, pattern, free, ...])            | A flag that takes one value, checked against `pattern` (or free text, or a directory under one of the dispatch roots). |

### Exceptions

| [`DuplicateFlagName`](_autosummary/hatchway.policy.html.md#hatchway.policy.DuplicateFlagName)   | A rule names the same flag twice (see [`duplicate_flag_names()`](_autosummary/hatchway.policy.html.md#hatchway.policy.duplicate_flag_names)).   |
|----------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------|

### *class* hatchway.policy.Decision(allowed, request, reason='', rule=None, argv=(), path='', stdin=None, located=None, quotes=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What the gate does with a request: run `argv`, print `path`, or refuse.

#### located *: [object](https://docs.python.org/3/builtins/functions.html#object)* *= None*

a `tree` rule’s checked path (`tree.Located`), carried to the gate that opens it

#### quotes *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

not for the log of a rule
whose words may be private

* **Type:**
  a refusal whose `reason` quotes a word of the request

### *exception* hatchway.policy.DuplicateFlagName

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A rule names the same flag twice (see [`duplicate_flag_names()`](_autosummary/hatchway.policy.html.md#hatchway.policy.duplicate_flag_names)).

### hatchway.policy.EXTENDING_KEYS *= frozenset({'drop', 'extends', 'narrow'})*

The keys only a profile *file* carries, resolved away before the profile is built.

### hatchway.policy.MAX_REQUEST_BYTES *= 120000*

The longest request in bytes, quoted and encoded as it is sent. Over SSH a request is one
argument, then one environment string, and Linux refuses either over 128 KiB; the rest is
room for the variable’s name and a marker word (`hatchway.gate.mark_request()`).

### hatchway.policy.MAX_REQUEST_CHARS *= 8192*

the whole request, less the text of a rule’s `stdin` flag.

* **Type:**
  The longest command line

### hatchway.policy.MAX_STDIN_CHARS *= 32000*

it never becomes an argument of the command.

* **Type:**
  The longest text for a rule’s `stdin` flag

### hatchway.policy.MCP_MODES *= ('on', 'confirm', 'flag', 'off')*

How a class that is not `read` may be reached over MCP (`[classes.NAME] mcp = ...`):
`flag` (the default: only while the file `allow-mcp-NAME` exists in the config folder),
`on` (the profile says the class is safe without anyone present: reversible, audited),
`confirm` (asked of a person at each call, through an injected confirmer: fails closed
when none is wired), `off` (never over MCP). Strictest last.

### hatchway.policy.NARROW_KEYS *= frozenset({'positional_pattern', 'tool', 'value_flags'})*

the rule it names and the two kinds of pattern.

* **Type:**
  What a `[[narrow]]` table may carry

### hatchway.policy.PROFILE_KEYS *= frozenset({'classes', 'instructions', 'name', 'rule', 'serve', 'snapshot'})*

The keys each table of a profile may carry. Any other key is refused when the profile loads:
an unknown key would be ignored, and some ignored keys widen access (`require_flag` for
`requires_flag` leaves a class with no gate; `rejects` for `reject` drops a value
flag’s refusals). Every load error is a `ValueError` (a `TypeError` would slip past the
loaders’ `except ValueError`), named by the table it is in.

### *class* hatchway.policy.Profile(rules, classes=dict(), name='', snapshot=(), instructions='', serve=(), warnings=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A named set of rules plus the gating of their classes.

#### rule_for(tokens)

The rule with the longest `match` that prefixes `tokens`.

* **Return type:**
  [`Rule`](_autosummary/hatchway.policy.html.md#hatchway.policy.Rule) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### serve *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

the classes a connector over this profile offers when the caller names none (empty:
reading only). A profile made for one purpose (`listening`) says so here.

#### warnings *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

what [`hatchway.check.check_profile()`](_autosummary/hatchway.check.html.md#hatchway.check.check_profile) found when the profile was loaded with
`check=True` (one line each); empty otherwise. Never consulted by a decision.

### *class* hatchway.policy.Rule(match, argv=(), kind='exec', klass='read', flags=frozenset({}), value_flags=(), max_positional=0, min_positional=0, positional_pattern='[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}', root='', help='', tool='', arg='', param='', stdin='', reply='', tail=(), positional_also=(), tree='', action='', withhold=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One allowed command shape.

`kind` is `exec` (run `argv` plus the checked extras), `file` (print one
file, named by the single positional argument, from the directory `root`) or `tree`
(`action` `list` or `read`: a folder or a text file anywhere under the folders the
machine’s config names for the tree `tree`; see [`hatchway.tree`](_autosummary/hatchway.tree.html.md#module-hatchway.tree)).
`klass` groups rules for gating: a class listed in the profile’s `[classes]`
table with `requires_flag` is refused until that flag file exists.

`tool`, `param` and `arg` only name things for other transports (the MCP
tool’s name, its positional parameter’s name and that parameter’s description); `stdin` names a `free` value flag
whose value is written to the command’s standard input instead of its arguments,
so a body of text (a note to publish) never lands in `argv`. `reply` shapes a
successful answer for those transports: a template whose only field is `{out}`, the
command’s output stripped (a published link turned into a line to paste elsewhere).
`tail` is fixed words placed after the request’s arguments (`-`, for a command
that reads its text from standard input only in that position). `withhold` keeps the
request’s arguments out of the gate’s log (the rule’s words and the arguments’ length
are logged instead), for arguments that are themselves personal data: search words, a
conversation’s reference naming the person written to.

#### positional_also *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

an argument must fullmatch every one too

* **Type:**
  narrowings of `positional_pattern` (`[[narrow]]`)

#### tree *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

the configured tree (`[trees.NAME]`) and `list` or `read`

* **Type:**
  a `tree` rule

### *class* hatchway.policy.ValueFlag(names, pattern='[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}', free=False, path_under_roots=False, required=False, reject=(), also=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A flag that takes one value, checked against `pattern` (or free text, or a
directory under one of the dispatch roots). `required`: a request without it is
refused (a close that must carry its comment, say). `reject`: pairs of (regex,
reason); a value any regex finds (`re.search`) is refused with that reason, which
says what to send instead (a handoff body that carries a note to the person, say).
The patterns are the profile’s data, so a profile adds a check without code.

#### also *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

a value must fullmatch every one as well

* **Type:**
  narrowings of `pattern` (`[[narrow]]`)

#### *classmethod* from_dict(d, `*`, where='')

A value flag from its table; `where` names what holds it (`rule ['gh', 'x']`).

* **Return type:**
  [`ValueFlag`](_autosummary/hatchway.policy.html.md#hatchway.policy.ValueFlag)

#### rejection(value)

The reason of the first `reject` pattern found in `value`, else ‘’.

```pycon
>>> vf = ValueFlag(("--text",), free=True, reject=((r"(?im)^paste this", "no"),))
>>> vf.rejection("Paste this into a chat:\nhello"), vf.rejection("hello")
('no', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.policy.decide(request, profile, `*`, flags_present=frozenset({}), dispatch_roots=(), roots=None, trees=None, expect=(), expect_class='', expect_mode='', mcp_default='on')

Decide what to do with `request` (the agent’s command line, as SSH hands it).

`flags_present` names the flag files that exist (a gated class needs its flag);
`dispatch_roots` are the directories a `path_under_roots` value must sit in;
`roots` maps a file rule’s `root` name to a directory; `trees` maps a tree rule’s
`tree` name to its configured [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree) (none: every tree rule is
refused).

`expect` (a rule’s `match`, sent by an MCP server with the request) refuses a request
this profile decides with any other rule, longer or shorter: a tool built from one
machine’s copy of a rule cannot reach a longer rule only the deciding machine’s profile
has, nor run under a broader rule when that profile lacks the tool’s own. It can only
refuse; left empty, nothing changes.

`expect_mode` (the mode the tool serves that rule in, [`effective_mcp_mode()`](_autosummary/hatchway.policy.html.md#hatchway.policy.effective_mcp_mode) of the tool’s
machine) refuses a request whose rule this profile reaches over MCP in another mode, with
`mcp_default` (this machine’s `[mcp] default`) standing for a class that says nothing.

`expect_class` (the class of that rule, sent the same way) refuses a request this profile
decides with the same `match` under another class: an MCP mode (`flag`, `confirm`,
`off`) is enforced only from the server’s own copy of the profile, so a far profile
that files the rule under a different class (say a stricter one, whose mode the server
never applied) must not serve it. It compares class names, not modes.

```pycon
>>> q = Profile.from_dict({"rule": [{"match": ["gh", "issue"], "argv": ["gh", "issue"]},
...     {"match": ["gh", "issue", "close"], "argv": ["gh", "issue", "close"]}]})
>>> decide("gh issue close 5", q, expect=["gh", "issue"]).reason
"this machine decides the request with another rule than the tool's 'gh issue'"
```

```pycon
>>> p = Profile.from_dict({"rule": [
...     {"match": ["snapshot"], "kind": "file", "root": "out"}]})
>>> decide("snapshot ../../.ssh/id_ed25519", p, roots={"out": "/tmp/o"}).allowed
False
```

* **Return type:**
  [`Decision`](_autosummary/hatchway.policy.html.md#hatchway.policy.Decision)

### hatchway.policy.describe(profile)

One line per rule, for the `help` answer an agent gets.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.policy.duplicate_flag_names(flags, value_flags)

The first name that appears twice among a rule’s `flags` and its value flags’ names, else ‘’.

A repeated name is ambiguous (`--a v --b w` refused as “given twice”; a name that is
both boolean and value lets `--both --both=1` through), so a rule may not carry one.

```pycon
>>> duplicate_flag_names(["-q"], [ValueFlag(("--a",)), ValueFlag(("--a", "--b"))])
'--a'
>>> duplicate_flag_names(["--both"], [ValueFlag(("--both",))])
'--both'
>>> duplicate_flag_names(["-q"], [ValueFlag(("--a", "-a"))])
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.policy.effective_mcp_mode(rule, profile, `*`, default='on')

How `rule` may be reached over MCP: `on` (a `read` rule always), `confirm`,
`flag` or `off`; `default` (the machine’s `[mcp] default`) when its class says nothing.

```pycon
>>> p = Profile.from_dict({"classes": {"w": {"mcp": "confirm"}},
...     "rule": [{"match": ["x"], "argv": ["x"], "class": "w"}]})
>>> effective_mcp_mode(p.rules[0], p)
'confirm'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.policy.flag_names(flags)

The flag file names in `flags`, as one set: the one reading every check of a flag uses.

A string is refused rather than read as its letters (or tested by substring, where
`"allow-mcp-w" in "allow-mcp-write"` would be true).

```pycon
>>> sorted(flag_names(["allow-mcp-w", "allow-mcp-w"]))
['allow-mcp-w']
>>> flag_names("allow-mcp-w")
Traceback (most recent call last):
...
TypeError: flags are a set of flag file names, not a string
```

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.policy.fullmatches(pattern, value, also=())

Whether `value` fullmatches `pattern` and every pattern of `also` (the narrowings).

```pycon
>>> fullmatches("[a-z]+", "abc", ("[a-c]+",)), fullmatches("[a-z]+", "xyz", ("[a-c]+",))
(True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.policy.is_match(match)

Whether `match` is what a rule’s `match` must be: a non-empty list of non-empty strings.

```pycon
>>> [is_match(m) for m in (["gh", "issue"], [], [""], [1], "gh", [["x"]])]
[True, False, False, False, False, False]
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### hatchway.policy.profile_parts(d, `*`, name='')

The fields of a [`Profile`](_autosummary/hatchway.policy.html.md#hatchway.policy.Profile) read from one table, each checked for its keys and type.

What one profile file can be refused for on its own, before `extends` merges it with
another, so a refusal names the file it is in. `Profile.from_dict()` adds what only the
whole profile can tell (a match given twice, a class with no table).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.policy.refuse_unknown_keys(d, known, where)

A `ValueError` naming `where` and the first key of `d` that `known` lacks, if any.

```pycon
>>> refuse_unknown_keys({"requires_flag": "x"}, CLASS_KEYS, "class 'w'")
>>> refuse_unknown_keys({"require_flag": "x"}, CLASS_KEYS, "class 'w'")
Traceback (most recent call last):
...
ValueError: class 'w': unknown key 'require_flag' (did you mean 'requires_flag'?); known: destructive, mcp, requires_flag
```

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### hatchway.policy.repeated_matches(matches)

Each `match` that appears more than once, in the order of its second appearance.

```pycon
>>> repeated_matches([["a"], ["a", "b"], ["a"], ["c"], ["a"]])
[('a',)]
>>> repeated_matches([["a"], ["a", "b"]])
[]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]]

### hatchway.policy.str_list(value, where, what='strings')

`value` as a tuple when it is a list of strings, else a `ValueError` naming `where`.

A bare string is refused: it would load as its characters.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.policy.tables(d, key, where)

`d[key]` when it is a list of tables (a bare table or string is refused).

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### hatchway.policy.tool_name(tool, match)

The name a rule is served under: its `tool` key, else its words joined by underscores.

The one spelling every name lookup uses (an MCP tool, a `drop`, a `[[narrow]]`), so a
name the operator reads in one place finds the same rule in another.

```pycon
>>> tool_name("", ["gh", "issue", "list"]), tool_name("issues", ["gh", "issue", "list"])
('gh_issue_list', 'issues')
>>> tool_name("", ["crowsnest", "--brief"])
'crowsnest___brief'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)


# _autosummary/hatchway.tree.html.md

# hatchway.tree

Read-only access to allowlisted folder trees: the `tree` rule kind.

A `tree` rule lets an agent list a folder or read a text file anywhere under the folders a
machine’s `config.toml` names, and nowhere else:

```default
[trees.files]
roots = { PP = "~/projects" }          # name -> folder; nothing is served without one
deny = ["~/projects/clients", "*recordings*"]   # required: [] is a decision too
max_bytes = 524288                     # a read is cut there, and says so
max_entries = 500                      # a listing is cut there, and says so
```

The rule names the tree and the action (`list` or `read`); the folders, the deny list and
the caps are the machine’s, in one place (its config), never the profile’s.

What keeps a request inside, in order:

1. **The words.** A path is absolute, `~/...`, or starts with a root’s name (`PP/...`,
   also `$PP/...`); a `..` part or an empty part (`a//b`) is refused outright.
2. **The canonical path.** The path is resolved (every symlink followed) and both the path as
   asked and the path it resolves to must lie under a root. A symlink inside a root that leads
   out of every root is refused, whatever it is called.
3. **The deny list**, checked on the path as asked and on the path it resolves to: a built-in
   floor that a config cannot remove (any hidden part such as `.env`, `.git`, `.ssh`; key,
   certificate, credential, token, cookie and secret files), plus the config’s own entries.
   Names are compared by a caseless key (Unicode case folding and normalisation), the way a
   case-insensitive file system (APFS, NTFS) compares them, so `Clients` or `ſecret` (long
   s) cannot slip past `clients` or `*secret*`.
4. **The open.** The resolved path is opened one part at a time from `/` with
   `O_NOFOLLOW`, so a part swapped for a symlink after the check is refused rather than
   followed. Where the system says which path an open file has (`F_GETPATH` on macOS,
   `/proc/self/fd` on Linux), that on-disk spelling is checked again. Only a regular file on
   the root’s own device is read: never a FIFO, a device, a mount, a file with other names (a
   hard link, which could be a secret under an innocent name), a binary, or a text holding a
   private key or a token.

Nothing here writes, runs or creates anything. The gate logs every request, as for any rule.

```pycon
>>> import tempfile, os
>>> d = Path(tempfile.mkdtemp()).resolve()
>>> _ = (d / "notes.md").write_text("hello")
>>> _ = (d / ".env").write_text("SECRET=1")
>>> t = Tree.from_mapping({"roots": {"PP": str(d)}, "deny": []})
>>> read_text(locate("PP/notes.md", t), t)
'hello'
>>> locate("PP/.env", t)
'hidden files and folders are never served'
>>> locate("/etc/passwd", t)
'outside the allowed folders (a listing with no path names them)'
```

### Module Attributes

| [`BINARY_PROBE`](_autosummary/hatchway.tree.html.md#hatchway.tree.BINARY_PROBE)      | Bytes looked at for a NUL byte, the sign of a binary file.                                                        |
|--------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------|
| [`DFLT_TREE_PATTERN`](_autosummary/hatchway.tree.html.md#hatchway.tree.DFLT_TREE_PATTERN) | printable, no control characters, bounded.                                                                        |
| [`DENY_FLOOR`](_autosummary/hatchway.tree.html.md#hatchway.tree.DENY_FLOOR)        | names (matched by caseless key, on every part of a path) that are never served, whatever the config says.         |
| [`SECRET_MARKERS`](_autosummary/hatchway.tree.html.md#hatchway.tree.SECRET_MARKERS)    | a file holding one is never served, whatever its name (a copy, a rename, a hard link the name checks cannot see). |

### Functions

| [`denial`](_autosummary/hatchway.tree.html.md#hatchway.tree.denial)(path, root, \*[, deny])   | Why `path` (under `root`) is never served, or `""`.                                                                                                                          |
|-----------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`key`](_autosummary/hatchway.tree.html.md#hatchway.tree.key)(name)                        | A name as a case-insensitive file system compares it: folded and normalised.                                                                                                 |
| [`list_dir`](_autosummary/hatchway.tree.html.md#hatchway.tree.list_dir)(located, tree)          | One line per entry of a folder (`d`/`f`/`l`, time, size, name), cut at `tree.max_entries`; never follows a link, and leaves out hidden and refused entries, saying how many. |
| [`list_roots`](_autosummary/hatchway.tree.html.md#hatchway.tree.list_roots)(tree)                 | The folders this tree serves, by name: what a path may start with.                                                                                                           |
| [`locate`](_autosummary/hatchway.tree.html.md#hatchway.tree.locate)(arg, tree)                | Check the path `arg` names against `tree`: a [`Located`](_autosummary/hatchway.tree.html.md#hatchway.tree.Located), or why not.                                                           |
| [`read_text`](_autosummary/hatchway.tree.html.md#hatchway.tree.read_text)(located, tree)         | The text of one regular file, cut at `tree.max_bytes` with a line saying so.                                                                                                 |
| [`trees_from_config`](_autosummary/hatchway.tree.html.md#hatchway.tree.trees_from_config)(d)             | Every `[trees.NAME]` table of a config, parsed.                                                                                                                              |

### Classes

| [`Located`](_autosummary/hatchway.tree.html.md#hatchway.tree.Located)(root, real)                         | A path the checks let through: its root, and its resolved path (no symlink in it).   |
|----------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------|
| [`Root`](_autosummary/hatchway.tree.html.md#hatchway.tree.Root)(name, given, real)                     | One allowed folder: its name, the folder as configured and where it resolves.        |
| [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)(roots[, deny, max_bytes, max_entries]) | One configured tree: its roots, the deny entries added to the floor, and the caps.   |

### Exceptions

| [`TreeRefusal`](_autosummary/hatchway.tree.html.md#hatchway.tree.TreeRefusal)   | A located path that still cannot be served (it changed, or it is not text).   |
|----------------------------------------------------------------|-------------------------------------------------------------------------------|

### hatchway.tree.BINARY_PROBE *= 8192*

Bytes looked at for a NUL byte, the sign of a binary file.

### hatchway.tree.DENY_FLOOR *= ('\*.pem', '\*.key', '\*.p12', '\*.pfx', '\*.p8', '\*.der', '\*.asc', '\*.jks', '\*.keystore', '\*.kdbx', '\*.gpg', '\*.ppk', '\*.ovpn', '\*.agekey', 'key.txt', 'keys.txt', '\*.keychain\*', '\*.mobileprovision', 'authkey_\*', 'wallet.dat', 'id_rsa\*', 'id_dsa\*', 'id_ecdsa\*', 'id_ed25519\*', 'authorized_keys', 'known_hosts', '\*secret\*', '\*credential\*', '\*password\*', '\*passwd\*', '\*apikey\*', '\*api_key\*', '\*api-key\*', '\*token\*.json', '\*tokens\*', '\*.token', 'token', 'token.txt', '\*_token', '\*-token', '\*.env', 'env.local', '\*.netrc', '\*.pypirc', '\*.npmrc', '\*htpasswd\*', 'rclone.conf', 'service-account\*.json', 'firebase-adminsdk\*', 'kubeconfig\*', '\*.kubeconfig', '\*.tfstate\*', '\*.tfvars', '\*cookie\*', '\*.har', 'auth.json', '\*storage\*state\*')*

names (matched by caseless key, on every part of a path) that are never served,
whatever the config says. Hidden parts (`.env`, `.git`, `.ssh`) are refused separately.

* **Type:**
  The floor

### hatchway.tree.DFLT_TREE_PATTERN *= '[^\\\\x00-\\\\x1f\\\\x7f]{1,1024}'*

printable, no control characters, bounded.

* **Type:**
  What a tree path may look like as a word

### *class* hatchway.tree.Located(root, real)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A path the checks let through: its root, and its resolved path (no symlink in it).

#### *property* shown *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

how the path is named back to the agent (never the absolute path).

* **Type:**
  `ROOT/rel`

### *class* hatchway.tree.Root(name, given, real)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One allowed folder: its name, the folder as configured and where it resolves.

### hatchway.tree.SECRET_MARKERS *= re.compile(b'-{5}BEGIN [A-Z0-9 ]\*PRIVATE KEY-{5}|BEGIN PGP PRIVATE KEY|AGE-SECRET-KEY-1|"private_key"\\\\s\*:|aws_secret_access_key\\\\s\*=|"refresh_token"\\\\s\*:|client-key-data:|\\\\bghp_[A-Za-z0-9]{30,}|\\\\bgithub_pat_[)*

a file holding one is never served, whatever
its name (a copy, a rename, a hard link the name checks cannot see).

* **Type:**
  Text that marks a private key or a live token

### *class* hatchway.tree.Tree(roots, deny=(), max_bytes=524288, max_entries=500)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One configured tree: its roots, the deny entries added to the floor, and the caps.

#### *classmethod* from_mapping(d, `*`, name='files')

Read `[trees.NAME]`; anything malformed raises, so the gate fails closed.

`deny` must be stated, even as `[]`: private folders are left out by a decision,
never served by an omission.

```pycon
>>> Tree.from_mapping({"roots": {}})
Traceback (most recent call last):
...
ValueError: [trees.files] roots must name at least one folder: {NAME = "path"}
```

* **Return type:**
  [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)

#### guarding(\*paths)

This tree with `paths` (the gate’s own config and records) denied as well.

* **Return type:**
  [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)

### *exception* hatchway.tree.TreeRefusal

Bases: [`Exception`](https://docs.python.org/3/builtins/exceptions.html#Exception)

A located path that still cannot be served (it changed, or it is not text).

### hatchway.tree.denial(path, root, `*`, deny=())

Why `path` (under `root`) is never served, or `""`.

The floor is checked on every part below the root; a config entry is a name glob (no
`/`: any part), a path glob relative to every root (`clients/*`), or an absolute
folder (`~/projects/clients`) that the path must not be in. Every comparison is by
caseless key.

```pycon
>>> r = Root("PP", Path("/p"), Path("/p"))
>>> denial(Path("/p/a/.git/config"), r)
'hidden files and folders are never served'
>>> denial(Path("/p/a/server.KEY"), r)
'this file or folder is never served (secrets, keys and private folders)'
>>> denial(Path("/p/Clients/x/notes.md"), r, deny=["/p/clients"])
'this file or folder is never served (secrets, keys and private folders)'
>>> denial(Path("/p/a/notes.md"), r, deny=["/p/clients", "*recordings*"])
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.key(name)

A name as a case-insensitive file system compares it: folded and normalised.

```pycon
>>> key("Client_ſecret.JSON") == key("client_secret.json")
True
>>> key("STRASSE") == key("straße")
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.list_dir(located, tree)

One line per entry of a folder (`d`/`f`/`l`, time, size, name), cut at
`tree.max_entries`; never follows a link, and leaves out hidden and refused entries,
saying how many.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.list_roots(tree)

The folders this tree serves, by name: what a path may start with.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.locate(arg, tree)

Check the path `arg` names against `tree`: a [`Located`](_autosummary/hatchway.tree.html.md#hatchway.tree.Located), or why not.

Both the path as asked and the path it resolves to must lie under a root and pass the
deny list; a path that does not exist is refused like one outside (nothing about the
machine’s files outside the roots is said). Never raises for anything the path holds.

* **Return type:**
  [`Located`](_autosummary/hatchway.tree.html.md#hatchway.tree.Located) | [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.read_text(located, tree)

The text of one regular file, cut at `tree.max_bytes` with a line saying so.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### hatchway.tree.trees_from_config(d)

Every `[trees.NAME]` table of a config, parsed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Tree`](_autosummary/hatchway.tree.html.md#hatchway.tree.Tree)]


# _autosummary/hatchway.tunnel.html.md

# hatchway.tunnel

Keep a reverse tunnel up, so a server can reach this machine’s gate through loopback.

A machine with no inbound route (a laptop behind NAT, a server that is not on the tailnet)
opens `ssh -N -R 127.0.0.1:PORT:127.0.0.1:22 SERVER` and keeps it up; the server’s MCP
transport ([`hatchway.mcp`](_autosummary/hatchway.mcp.html.md#module-hatchway.mcp), `ssh_runner`) then reaches this machine’s sshd, and so
its gate, at `127.0.0.1:PORT` on the server. This module renders and installs that job as
a launchd agent (macOS) or a systemd user unit (Linux), the way `hatchway schedule` does
for the snapshot, and reports whether the far end is listening.

Anyone who can log in on the server can reach this machine’s whole sshd through that port, so
the protection is the confined key (forced command, `restrict`), not the port. The far end asks for loopback only; a server whose sshd says `GatewayPorts yes` binds every address anyway, which `tunnel_status` reports as `exposed`. What can be done through
the tunnel is still only what the confined key’s forced command allows, and the key line
should carry `from="127.0.0.1,::1"` (`hatchway authorize --from 127.0.0.1,::1`), since
that is where a connection through the tunnel appears to come from.

Every function that touches the system takes `run` (default `subprocess.run`), `home`
and `platform`, so tests assert on the rendered text and the commands without loading a job.

```pycon
>>> "-R 127.0.0.1:2222:127.0.0.1:22" in " ".join(tunnel_argv("host", 2222))
True
```

### Functions

| [`install_tunnel`](_autosummary/hatchway.tunnel.html.md#hatchway.tunnel.install_tunnel)(server, port, \*[, ...])           | Write the job and load it.                                                                            |
|----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------|
| [`remove_tunnel`](_autosummary/hatchway.tunnel.html.md#hatchway.tunnel.remove_tunnel)(server, port, \*[, dry_run, ...])   | Stop and delete the job that listens on `port` (and free a shared master's forward).                  |
| [`tunnel_argv`](_autosummary/hatchway.tunnel.html.md#hatchway.tunnel.tunnel_argv)(server, port, \*[, local_port, ssh])  | The ssh command that holds the tunnel: loopback on both ends.                                         |
| [`tunnel_status`](_autosummary/hatchway.tunnel.html.md#hatchway.tunnel.tunnel_status)(server, port, \*[, home, ...])      | Whether the job is installed here and whether the far end is listening on `server` (`None`: unknown). |
| [`tunnel_units`](_autosummary/hatchway.tunnel.html.md#hatchway.tunnel.tunnel_units)(server, port, \*[, local_port, ...]) | `{path: text}` of the launchd plist (macOS) or the systemd user unit (elsewhere).                     |

### hatchway.tunnel.install_tunnel(server, port, \*, local_port=22, dry_run=False, home=None, platform=None, run=<function run>, ssh=None, which=<function which>)

Write the job and load it. `dry_run` returns the files and their text and touches nothing.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.tunnel.remove_tunnel(server, port, \*, dry_run=False, home=None, platform=None, run=<function run>, local_port=22, ssh=None, which=<function which>)

Stop and delete the job that listens on `port` (and free a shared master’s forward).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.tunnel.tunnel_argv(server, port, `*`, local_port=22, ssh='/usr/bin/ssh')

The ssh command that holds the tunnel: loopback on both ends.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### hatchway.tunnel.tunnel_status(server, port, \*, home=None, platform=None, run=<function run>, timeout=20, ssh=None, which=<function which>)

Whether the job is installed here and whether the far end is listening on `server` (`None`: unknown).

One ssh login (batch mode) asks the server both questions, so a name that resolves to
several machines cannot answer them from two: `nc -z 127.0.0.1 PORT` (the tunnel being up
and something accepting on its loopback port are one fact), then its listening sockets
(`ss`, else `netstat`), which say where the port is bound: `exposed` is True beyond
loopback, `None` when they could not be read (unknown, never safe). Without `nc` there
the sockets also say whether it listens; with neither, `listening` is `None`.

The ssh configuration is read again (the job reads `~/.ssh/config` on each restart, so a
forward added since the install shows up only now): `config_forwards` lists what it adds,
and `config_error` says why it could not be read. It is read here, in this shell’s
environment: a `Match exec` that tests differently under launchd or systemd is not seen.

Only the far probe’s own output between its marks counts: `listening` is the line just
before the last begin mark, and the socket listing is what lies between the begin and the
end mark, and the marks carry a token made for this probe, so nothing printed before the
command ran (a login banner, even one ending in the listening line) can forge them (#118).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### hatchway.tunnel.tunnel_units(server, port, `*`, local_port=22, ssh='/usr/bin/ssh', home=None, platform=None)

`{path: text}` of the launchd plist (macOS) or the systemd user unit (elsewhere).

The ssh must be an absolute, normalized path (no `..`, `.` or `//`), with no
control character or byte that is not UTF-8. For systemd, which reads the path itself,
also no `$`, backslash, quote or glob character; launchd runs `ProgramArguments`
with no shell, so on macOS those are written as they are.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]


# ai-agents.html.md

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


# about-this-build.html.md

# About this build

This documentation was built on **2026-12-26 03:59 UTC** from commit 6c444d4 on branch main, for **hatchway 0.0.126** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.126) is behind the latest release on PyPI (0.0.127): `pip install hatchway` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 6c444d46ee78c749a2f52af116815024008a1e57 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 51893368040                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 6c444d46ee78c749a2f52af116815024008a1e57 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                                         |
|---------------|-----------------------------------------|
| theme         | auto (Sphinx theme pydata_sphinx_theme) |
| accent        | #006c34                                 |
| api_generator | autosummary                             |
| ignore        | tests/, scrap/, examples/               |
| agent_outputs | true                                    |
| aggregates    | md                                      |
| ai_artifacts  | true                                    |

## Package on PyPI

Latest release: 0.0.127, newer than the documented version (0.0.126).

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 6c444d46ee78c749a2f52af116815024008a1e57
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).


