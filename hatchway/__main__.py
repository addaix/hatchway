"""The ``hatchway`` command line.

    hatchway gate --agent muse          # the forced command sshd runs (reads $SSH_ORIGINAL_COMMAND)
    hatchway check "crowsnest triage"   # what the gate would do, without running it
    hatchway help                       # every allowed request, one per line
    hatchway snapshot                   # run the snapshot requests now
    hatchway authorize KEY --agent muse --from 100.x.y.z # add the confined authorized_keys line
    hatchway revoke --agent muse        # remove it
    hatchway check-keys                 # warn about lines any tailnet node may use
    hatchway schedule --every 300       # run the snapshot on a timer (launchd / systemd)
    hatchway tunnel --to SERVER          # keep a reverse ssh tunnel up (launchd / systemd)
    hatchway install-skills             # link the bundled skills into Claude homes
    hatchway profile apply PATCH.toml   # change the private profile, check it, restore on a mismatch
    hatchway setup KEY --agent muse --from 100.x.y.z # all of the above, in order, on a new machine
    hatchway log                        # the last calls an agent made
    hatchway audit --out audit.html     # who changed what, when: one page from the log
    hatchway mcp --profile claude-ai    # the profile as MCP tools (needs hatchway[mcp])

The CLI is plain ``argparse`` on purpose: a gate should import as little as possible.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys

from hatchway.config import ProfileError, RootRefusal, UnitNotWritten, load_profile

_FROM_REQUIRED = (
    "hatchway: say where the agent connects from: --from <its address> "
    "(`tailscale ip -4` on its machine; recommended), --from tailnet (every node of the tailnet), "
    "or --anywhere (no restriction)"
)


#: commands that write or run something: as root they run only in root's own environment
#: (:func:`hatchway.install.root_environment`); the gate gets its environment from sshd
ROOT_CLEAN_COMMANDS = frozenset(
    {"setup", "schedule", "snapshot", "authorize", "revoke", "install-skills", "profile",
     "tunnel", "mcp", "connector", "audit"}
)  # fmt: skip


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False) if not isinstance(obj, str) else obj)


def _connector(args, ap, settings) -> int:
    from hatchway import connector as cn

    if args.set_credentials:
        import getpass

        cid = input("OAuth client id: ").strip()
        secret = getpass.getpass("OAuth client secret (hidden): ").strip()
        if not cid or not secret:
            ap.error("both are needed")
        path = cn.save_credentials(cid, secret, settings=settings)
        print(f"saved to {path} (secret length {len(secret)})")
        return 0
    if not args.allow or not args.public_url:
        ap.error("--allow and --public-url are needed")
    try:
        allow = cn.parse_allow(args.allow)
    except ValueError as e:
        ap.error(str(e))
    if args.check:
        print(cn.funnel_line(args.port))
        ok, what = cn.probe(args.public_url)
        print(("answers: " if ok else "does not answer: ") + what)
        return 0 if ok else 1
    classes = (
        [x.strip() for x in args.classes.split(",") if x.strip()] if args.classes else None
    )
    if args.install:
        from hatchway.jobs import load_user_job, refuse_steerable_units

        run = [
            cn.hatchway_bin_for_service(),
            "connector",
            "--profile",
            args.profile,
            "--allow",
            str(allow),
            "--public-url",
            args.public_url,
            "--port",
            str(args.port),
        ] + (["--classes", args.classes] if args.classes else [])
        units = cn.connector_units(run, log=settings.data_dir / "connector.log")
        loaded = None
        try:
            refuse_steerable_units(units)  # as root: before the dry run, so it says so too
            for path in units:
                print(("would write " if args.dry_run else "writing ") + path)
            if not args.dry_run:
                loaded = load_user_job(
                    cn.LAUNCHD_LABEL if sys.platform == "darwin" else cn.SYSTEMD_UNIT,
                    units,
                    unit=cn.SYSTEMD_UNIT,
                    restart=True,  # one that runs already would go on as it was told before
                )
        except ValueError as e:  # a refusal (as root, a HOME another user can steer)
            print(f"hatchway: {e}", file=sys.stderr)
            return 2
        if not args.dry_run and loaded is None:
            print(
                "hatchway: no launchd or systemd here, so nothing runs it yet; keep this "
                f"running yourself: {shlex.join(run)}",
                file=sys.stderr,
            )
            return 1
        print(f"then publish it: {cn.funnel_line(args.port)}")
        return 0
    server = cn.mk_connector(
        args.profile,
        allow=allow,
        public_url=args.public_url,
        classes=classes,
        settings=settings,
    )
    print(
        f"serving {args.profile} for {allow} on 127.0.0.1:{args.port}; publish: {cn.funnel_line(args.port)}",
        file=sys.stderr,
    )
    server.run(transport="streamable-http", host="127.0.0.1", port=args.port)
    return 0


def _print_profiles(name: str | None = None) -> int:
    """One line per name: the file it resolves to, then the files it shadows.

    A file that shadows another without extending it replaces that profile outright (every
    rule and every ``requires_flag`` of the one below is gone); it is marked so.
    """
    import tomllib

    from hatchway.config import profile_candidates, profile_dirs

    names = (
        [name] if name else sorted({p.stem for d in profile_dirs() for p in d.glob("*.toml")})
    )
    status = 0
    for n in names:
        try:
            found = profile_candidates(n)
        except ValueError as e:
            print(f"{n}: {e}")
            status = 1
            continue
        if not found:
            print(f"{n}: not found in {', '.join(map(str, profile_dirs()))}")
            status = 1
            continue
        extends = tomllib.loads(found[0].read_text()).get("extends", ())
        extends = [extends] if isinstance(extends, str) else list(extends)
        mark = "" if len(found) == 1 or n in extends else "  (replaces, does not extend)"
        print(f"{n}: {found[0]}{mark}" + "".join(f"\n    shadows {q}" for q in found[1:]))
    return status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hatchway", description=__doc__.splitlines()[1])
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gate", help="the forced command: decide and run $SSH_ORIGINAL_COMMAND")
    g.add_argument("--agent", default="agent")
    g.add_argument("--profile")
    g.add_argument("--request", help="use this instead of $SSH_ORIGINAL_COMMAND (testing)")

    c = sub.add_parser("check", help="what the gate would do with a request; runs nothing")
    c.add_argument("request")
    c.add_argument("--profile")

    h = sub.add_parser("help", help="every allowed request")
    h.add_argument("--profile")

    s = sub.add_parser("snapshot", help="run the profile's snapshot requests now")
    s.add_argument("--profile")

    a = sub.add_parser("authorize", help="add the confined authorized_keys line for a key")
    a.add_argument("public_key", help="the whole public key line, quoted")
    a.add_argument("--agent", required=True)
    a.add_argument("--profile")
    a.add_argument(
        "--from",
        dest="from_",
        default=None,
        help="where the agent connects from: its address (what `tailscale ip -4` prints on its machine), "
        "a comma-separated list, or the word `tailnet` for the whole Tailscale range. Required unless --anywhere",
    )
    a.add_argument(
        "--anywhere", action="store_true", help="no from= restriction (not with --from)"
    )
    a.add_argument("--authorized-keys", default="~/.ssh/authorized_keys")
    a.add_argument("--replace", action="store_true")
    a.add_argument("--dry-run", action="store_true")

    r = sub.add_parser("revoke", help="remove the gate's lines for an agent")
    r.add_argument("--agent", required=True)
    r.add_argument("--authorized-keys", default="~/.ssh/authorized_keys")
    r.add_argument("--dry-run", action="store_true")

    t = sub.add_parser("schedule", help="run the snapshot on a timer")
    t.add_argument("--every", type=int, default=300, help="seconds (default 300)")
    t.add_argument("--dry-run", action="store_true")
    t.add_argument("--status", action="store_true", help="who schedules it, and its state")
    t.add_argument(
        "--no-whenthen",
        action="store_true",
        help="use launchd/systemd even when whenthen is there",
    )
    t.add_argument("--source", default="hatchway schedule", help="whenthen: who asked")
    t.add_argument(
        "--quote", default="", help="whenthen: the request, in the words it was made"
    )

    tn = sub.add_parser(
        "tunnel",
        help="keep a reverse ssh tunnel to a server up (launchd / systemd), so it reaches this gate",
    )
    tn.add_argument(
        "--to",
        required=True,
        metavar="SERVER",
        help="the server (host, ssh alias or user@host)",
    )
    tn.add_argument(
        "--port", type=int, default=2222, help="loopback port on the server (default 2222)"
    )
    tn.add_argument(
        "--local-port", type=int, default=22, help="this machine's sshd port (default 22)"
    )
    tn_mode = tn.add_mutually_exclusive_group()
    tn_mode.add_argument(
        "--remove", action="store_true", help="stop the job and delete its files"
    )
    tn_mode.add_argument(
        "--status", action="store_true", help="is the job installed, is the far end listening"
    )
    tn.add_argument("--dry-run", action="store_true", help="print the files; change nothing")

    k = sub.add_parser("install-skills", help="link the bundled skills into Claude homes")
    k.add_argument("--home", action="append", help="a Claude home; repeat for several")
    k.add_argument("--force", action="store_true")
    k.add_argument("--dry-run", action="store_true")

    su = sub.add_parser("setup", help="config, self-test, authorize, snapshot timer, skills")
    su.add_argument("public_key")
    su.add_argument("--agent", required=True)
    su.add_argument(
        "--from", dest="from_", help="as for authorize: an address, a list, or `tailnet`"
    )
    su.add_argument("--anywhere", action="store_true", help="no from= restriction")
    su.add_argument("--every", type=int, default=300, help="snapshot seconds; 0 for none")
    su.add_argument("--no-skills", action="store_true")

    pr = sub.add_parser(
        "profiles", help="every profile name and the file it resolves to (and what it shadows)"
    )
    pr.add_argument("name", nargs="?", help="only this name")
    pf = sub.add_parser("profile", help="change this machine's private profile, and prove it")
    pfs = pf.add_subparsers(dest="profile_cmd", required=True)
    ap_ = pfs.add_parser(
        "apply",
        help="merge a patch of [[rule]] tables into the private profile, check what must be allowed "
        "and refused, and restore the profile when any answer is wrong (a dry run unless --apply)",
    )
    ap_.add_argument("patch", help="a TOML file of [[rule]] / [classes.NAME] tables")
    ap_.add_argument(
        "--expect-allowed",
        action="append",
        default=[],
        metavar="FILE",
        help="requests, one per line, that must be allowed",
    )
    ap_.add_argument(
        "--expect-refused",
        action="append",
        default=[],
        metavar="FILE",
        help="requests, one per line, that must be refused",
    )
    ap_.add_argument("--flag", help="create the flag file allow-NAME a gated class needs")
    ap_.add_argument(
        "--profile", help="the private profile to change (default: the configured one)"
    )
    ap_.add_argument(
        "--apply",
        action="store_true",
        help="really change the profile (the default is a dry run)",
    )
    cp = sub.add_parser(
        "check-profile",
        help="warn when a profile redefines a bundled rule (it will miss later fixes) or drops a rule's class",
    )
    cp.add_argument(
        "name", nargs="?", help="a profile name or path (default: the configured one)"
    )
    cp.add_argument("--strict", action="store_true", help="exit 1 when there is any finding")
    ck = sub.add_parser(
        "check-keys",
        help="warn about gate lines in authorized_keys that any tailnet node (or any address) may use",
    )
    ck.add_argument("--authorized-keys", default="~/.ssh/authorized_keys")
    ck.add_argument("--strict", action="store_true", help="exit 1 when there is any finding")
    lg = sub.add_parser("log", help="the last calls made through the gate")
    lg.add_argument("-n", type=int, default=20)
    au = sub.add_parser(
        "audit", help="one HTML page from the log: who changed what, when (newest first)"
    )
    window = au.add_mutually_exclusive_group()
    window.add_argument(
        "--since",
        help="a span back from now (30m, 24h, 7d, 2w) or a date (2026-12-01); default 7d",
    )
    window.add_argument("--all", action="store_true", help="the whole log")
    au.add_argument(
        "--out",
        help="write the page to this regular file (mode 0600); - or nothing: stdout",
    )

    m = sub.add_parser("mcp", help="serve the profile as MCP tools (needs hatchway[mcp])")
    m.add_argument("--profile")
    m.add_argument("--ssh", help="send each call to this [user@]host's gate instead")
    m.add_argument("--identity", help="the ssh key for --ssh")
    m.add_argument(
        "--mark",
        action="store_true",
        help="with --ssh: mark each request so the far gate logs via=mcp and the claimed "
        "client, and refuses a call its own profile decides with another rule, class or "
        "mode than the tool's (the far gate must know the marker, or it refuses every "
        "request); without it the far gate checks none of these",
    )
    m.add_argument(
        "--classes",
        help="comma separated (default: the profile's own `serve` classes, else read)",
    )
    m.add_argument("--http", type=int, help="serve streamable HTTP on 127.0.0.1:PORT")
    m.add_argument(
        "--no-auth",
        action="store_true",
        help="required with --http: this serves WITHOUT authentication, to this machine",
    )
    m.add_argument("--list", action="store_true", help="print the tools and exit")
    m.add_argument(
        "--tag", help="the name the client knows this connector by: starts every description"
    )

    c = sub.add_parser(
        "connector",
        help="serve a profile to claude.ai from this machine (OAuth, one identity)",
    )
    c.add_argument("--profile", default="claude-ai")
    c.add_argument("--allow", help="the one identity: github:<login> or google:<email>")
    c.add_argument("--public-url", help="the https URL the tunnel publishes (no path)")
    c.add_argument("--port", type=int, default=8799)
    c.add_argument("--classes", help="comma separated (default: the profile's own, else read)")
    c.add_argument(
        "--set-credentials",
        action="store_true",
        help="store the OAuth app's client id and secret (secret read with echo off)",
    )
    c.add_argument(
        "--check",
        action="store_true",
        help="print the tunnel line and test that the public URL answers",
    )
    c.add_argument(
        "--install",
        action="store_true",
        help="keep it running: a launchd agent or systemd user unit",
    )
    c.add_argument(
        "--dry-run", action="store_true", help="with --install: print what would be written"
    )

    args = ap.parse_args(argv)
    if args.cmd in ROOT_CLEAN_COMMANDS:
        from hatchway.install import root_environment

        try:  # as root: refused, or root's own environment, before settings are read
            root_environment()
        except ValueError as e:
            print(f"hatchway: {e}", file=sys.stderr)
            return 2
    from hatchway.gate import gate, settings_or_refusal, utf8_output

    if args.cmd == "gate":  # it reads the settings itself: one it cannot read is a refusal
        utf8_output()
        return gate(args.request, agent=args.agent, profile=args.profile)
    settings, unread = settings_or_refusal()
    if unread:
        where = settings.config_dir / "config.toml"
        print(f"hatchway: {where} does not load: {unread}", file=sys.stderr)
        return 2
    try:
        return _command(args, ap, settings)
    except (ProfileError, RootRefusal) as e:  # one line, not a traceback: refused at load,
        print(f"hatchway: {e}", file=sys.stderr)  # or as root (authorize, setup, connector)
        return 2
    except UnitNotWritten as e:
        print(f"hatchway: {e}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:  # launchctl, systemctl, rsync: it said why
        print(
            f"hatchway: {' '.join(map(str, e.cmd))} failed ({e.returncode})", file=sys.stderr
        )
        return 1


def _command(args, ap, settings) -> int:
    """Run the command ``args`` names (``ap`` is the parser, for its usage errors)."""
    if args.cmd == "connector":
        return _connector(args, ap, settings)

    if args.cmd == "mcp":
        from hatchway.mcp import local_runner, mk_server, mk_tools, ssh_runner

        classes = (
            [c.strip() for c in args.classes.split(",") if c.strip()]
            if args.classes is not None
            else None
        )
        if args.mark and not args.ssh:
            ap.error("--mark is for --ssh: the local runner already logs via and client")
        runner = (
            ssh_runner(args.ssh, identity=args.identity, mark=args.mark)
            if args.ssh
            else local_runner(profile=args.profile or settings.profile)
        )
        name = args.profile or settings.profile
        if args.ssh and not args.profile:
            ap.error("--ssh needs --profile: the far gate decides with the profile it is told")
        profile = load_profile(name, settings=settings, check=True)
        for line in profile.warnings:  # a long-lived server says so once, on stderr
            print(f"hatchway: {line}", file=sys.stderr)
        if args.http and not args.no_auth:
            ap.error(
                "--http serves with no authentication (any process here can call it); "
                "pass --no-auth to accept that, or serve hatchway.mcp.mk_server(auth=...)"
            )
        if args.list:
            for t in mk_tools(profile, runner=runner, classes=classes):
                print(f"{t.__name__}{t.__signature__}  {t.__doc__}")
            return 0
        server = mk_server(
            profile, runner=runner, settings=settings, classes=classes, tag=args.tag
        )
        if args.http:
            server.run(transport="streamable-http", host="127.0.0.1", port=args.http)
        else:
            server.run()
        return 0
    if args.cmd in ("check", "help"):
        from hatchway.policy import decide, describe

        profile = load_profile(args.profile or settings.profile, settings=settings)
        if args.cmd == "help":
            _print("\n".join(describe(profile)))
            return 0
        d = decide(
            args.request,
            profile,
            flags_present=settings.flags_present(),
            dispatch_roots=settings.dispatch_roots,
            roots=settings.all_roots(),
            trees=settings.served_trees(),
        )
        _print(
            {
                "allowed": d.allowed,
                "reason": d.reason,
                "class": d.klass,
                "argv": list(d.argv),
                "path": d.path,
            }
        )
        return 0 if d.allowed else 126
    if args.cmd == "snapshot":
        from hatchway.snapshot import snapshot

        _print(snapshot(profile=args.profile, settings=settings))
        return 0
    if args.cmd == "authorize":
        from hatchway.install import authorize, resolve_from

        if args.anywhere and args.from_:
            print("hatchway: --from and --anywhere exclude each other", file=sys.stderr)
            return 2
        if not (args.anywhere or args.from_):
            print(_FROM_REQUIRED, file=sys.stderr)
            return 2
        from_ = None if args.anywhere else resolve_from(args.from_)
        res = authorize(
            args.public_key,
            agent=args.agent,
            profile=args.profile,
            from_=from_,
            authorized_keys=args.authorized_keys,
            replace=args.replace,
            dry_run=args.dry_run,
            settings=settings,
        )
        _print(res)
        return 1 if res["action"] == "conflict" else 0
    if args.cmd == "revoke":
        from hatchway.install import revoke

        _print(
            revoke(
                args.agent,
                authorized_keys=args.authorized_keys,
                dry_run=args.dry_run,
                settings=settings,
            )
        )
        return 0
    if args.cmd == "schedule":
        from hatchway.install import install_schedule, schedule_status

        if args.status:
            _print(schedule_status())
            return 0
        try:
            res = install_schedule(
                every=args.every,
                dry_run=args.dry_run,
                use_whenthen=False if args.no_whenthen else None,
                source=args.source,
                quote=args.quote,
            )
        except ValueError as error:  # a refusal (as root, a HOME another user can steer)
            print(f"hatchway: {error}", file=sys.stderr)
            return 2
        _print(res)
        return 1 if "error" in res else 0  # nothing runs the snapshot as asked
    if args.cmd == "tunnel":
        from hatchway import tunnel

        try:
            if args.status:
                res = tunnel.tunnel_status(args.to, args.port)
            elif args.remove:
                res = tunnel.remove_tunnel(
                    args.to, args.port, local_port=args.local_port, dry_run=args.dry_run
                )
            else:
                res = tunnel.install_tunnel(
                    args.to, args.port, local_port=args.local_port, dry_run=args.dry_run
                )
        except ValueError as error:
            print(f"hatchway: {error}", file=sys.stderr)
            return 2
        _print(res)
        if not args.status:
            return 0
        config_bad = bool(res.get("config_forwards") or res.get("config_error"))
        if config_bad:
            print(
                "hatchway: the ssh configuration now changes what the tunnel opens or cannot "
                f"be read ({'; '.join(res['config_forwards']) or res['config_error']}): "
                "reinstall with an alias without those settings",
                file=sys.stderr,
            )
        if res.get("exposed"):
            print(
                f"hatchway: the far end listens beyond loopback ({', '.join(res['bound'])}): "
                "the server's sshd has `GatewayPorts yes`, so anyone who reaches the server "
                "reaches this machine's sshd; set it to `no` or `clientspecified` there",
                file=sys.stderr,
            )
            return 1
        if res["listening"] and res.get("exposed") is None:
            print(
                "hatchway: the far end listens, but the server's sockets could not be read "
                "(no `ss` or `netstat` there, or its login shell refused the command), so "
                "whether it is reachable beyond loopback is unknown: check `GatewayPorts` "
                "there (`sshd -T | grep -i gatewayports`)",
                file=sys.stderr,
            )
            return 1
        return 0 if res["listening"] and not config_bad else 1
    if args.cmd == "install-skills":
        from hatchway.install import install_skills

        rows = install_skills(homes=args.home, force=args.force, dry_run=args.dry_run)
        _print(rows)
        return 1 if any(r["action"] == "conflict" for r in rows) else 0
    if args.cmd == "setup":
        from hatchway.install import resolve_from, setup

        if args.anywhere and args.from_:
            print("hatchway: --from and --anywhere exclude each other", file=sys.stderr)
            return 2
        if not (args.anywhere or args.from_):
            print(_FROM_REQUIRED, file=sys.stderr)
            return 2
        res = setup(
            args.public_key,
            agent=args.agent,
            from_=None if args.anywhere else resolve_from(args.from_),
            every=args.every or None,
            skills=not args.no_skills,
            settings=settings,
        )
        _print(res)
        return 0 if "stopped" not in res and res["authorize"]["action"] != "conflict" else 1
    if args.cmd == "profile":
        from hatchway.apply import PatchError, apply_patch, read_requests

        try:
            res = apply_patch(
                args.patch,
                expect_allowed=[r for f in args.expect_allowed for r in read_requests(f)],
                expect_refused=[r for f in args.expect_refused for r in read_requests(f)],
                flag=args.flag,
                profile=args.profile,
                apply=args.apply,
                settings=settings,
            )
        except (PatchError, OSError, ValueError) as error:  # ValueError covers UnicodeError
            print(f"hatchway: {error}", file=sys.stderr)
            return 2
        _print(res)
        return 0 if res["ok"] else 1

    if args.cmd == "check-keys":
        from hatchway.install import check_keys

        findings = check_keys(args.authorized_keys)
        _print(
            "\n".join(f"line {f['line']} ({f['agent']}): {f['warning']}" for f in findings)
            or "no findings"
        )
        return 1 if findings and args.strict else 0
    if args.cmd == "profiles":
        return _print_profiles(args.name)
    if args.cmd == "check-profile":
        from hatchway.check import check_profile

        findings = check_profile(args.name, settings=settings)
        _print("\n".join(f.line() for f in findings) or "no findings")
        if any(f.refused_at_load for f in findings):
            return 1  # the gate would refuse every request: never a pass, strict or not
        return 1 if args.strict and any(not f.informational for f in findings) else 0
    if args.cmd == "log":
        path = settings.data_dir / "calls.jsonl"
        lines = (
            [x for x in path.read_text().split("\n") if x][-args.n :] if path.exists() else []
        )
        _print("\n".join(lines) or "(no calls yet)")
        return 0
    if args.cmd == "audit":
        from pathlib import Path

        from hatchway.audit import (
            DFLT_SINCE,
            audit_page,
            out_refusal,
            parse_since,
            read_calls,
            write_page,
        )

        try:
            since = (
                None
                if args.all
                else parse_since(DFLT_SINCE if args.since is None else args.since)
            )
        except ValueError as e:
            ap.error(str(e))
        records, unreadable = read_calls(settings.data_dir / "calls.jsonl", since=since)
        page = audit_page(records, since=since, unreadable=unreadable)
        if args.out and args.out != "-":
            out = Path(args.out).expanduser()
            if not out.parent.is_dir() or out.is_dir():
                ap.error(f"--out {args.out}: give a file in a folder that exists")
            # a FIFO, a device or a link to one (/dev/stdout) would be replaced by the
            # page, as root a 0600 file: only a regular file is (#142)
            if why := out_refusal(out):
                ap.error(f"--out {args.out}: {why} (give - for stdout)")
            try:
                _print(str(write_page(out, page)))
            except OSError as e:
                ap.error(f"--out {args.out}: {e.strerror or e}")
        else:
            sys.stdout.write(page)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
