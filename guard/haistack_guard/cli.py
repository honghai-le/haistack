"""Command line for the haistack guard."""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import sys
from typing import List, Optional

from . import __version__
from .audit import verify_dir, verify_file
from .config import PolicyError, build_context, kill_switch_reason, resolve_home, system_dir
from .injection import scan_text, significant
from .normalize import normalize
from .policy import evaluate
from .secrets import find_secrets
from .state import SessionState, safe_session_id


def _ctx(args: argparse.Namespace, engine: str = "claude", session: str = ""):  # type: ignore[no-untyped-def]
    return build_context(args.policy, args.home, getattr(args, "cwd", None) or os.getcwd(), engine,
                         safe_session_id(session, engine))


def cmd_hook(args: argparse.Namespace) -> int:
    from .hooks import run
    return run(args.engine, args.event, args.policy, args.home)


def cmd_check(args: argparse.Namespace) -> int:
    ctx = _ctx(args, args.engine)
    tool_input = json.loads(args.input) if args.input else {}
    call = normalize(args.engine, args.tool, tool_input, ctx.policy.get("meta_tools", []))
    decision = evaluate(ctx, call, tainted=args.tainted)
    print(json.dumps(decision.to_dict(), indent=2))
    return 0 if decision.decision == "allow" else 1


MAX_SCAN_BYTES = 5 * 1024 * 1024


def _read_inputs(paths: List[str], use_stdin: bool, excludes: List[str]):  # type: ignore[no-untyped-def]
    """Yield (name, text). text is None when a file cannot be read (the scan fails closed)."""
    if use_stdin or not paths:
        yield "<stdin>", sys.stdin.read()
    for path in paths:
        norm = path.replace("\\", "/")
        if any(fnmatch.fnmatch(norm, pat) for pat in excludes):
            continue
        if os.path.isdir(path):
            continue
        try:
            if os.path.getsize(path) > MAX_SCAN_BYTES:
                sys.stderr.write("haistack-guard: skipped %s (larger than 5 MB)\n" % path)
                continue
            with open(path, "rb") as fb:
                data = fb.read()
        except OSError as exc:
            sys.stderr.write("haistack-guard: cannot read %s: %s\n" % (path, exc))
            yield path, None
            continue
        if b"\x00" in data[:8192]:
            continue  # binary file
        yield path, data.decode("utf-8", errors="replace")


def cmd_scan(args: argparse.Namespace) -> int:
    failed = False
    report = []
    for name, text in _read_inputs(args.paths, args.stdin, args.exclude or []):
        if text is None:
            failed = True
            report.append({"file": name, "kind": "unreadable", "confidence": "high", "severity": "high",
                           "line": 0, "snippet": "the file could not be read, so it was not scanned"})
            continue
        if args.what == "secrets":
            for f in find_secrets(text):
                line = text.count("\n", 0, f.start) + 1
                fail = f.confidence == "high" or args.fail_on == "medium"
                failed = failed or fail
                report.append({"file": name, "line": line, "kind": f.kind, "confidence": f.confidence})
        else:
            for f in significant(scan_text(text), args.fail_on):
                failed = True
                report.append({"file": name, "kind": f.kind, "severity": f.severity, "snippet": f.snippet})
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        for r in report:
            if args.what == "secrets":
                print("%s:%s: %s (%s confidence)" % (r["file"], r["line"], r["kind"], r["confidence"]))
            else:
                print("%s: %s (%s): %s" % (r["file"], r["kind"], r["severity"], r["snippet"]))
        if not report:
            print("haistack-guard: no %s found" % ("secrets" if args.what == "secrets" else "injection signals"))
    return 1 if failed else 0


def cmd_audit_verify(args: argparse.Namespace) -> int:
    problems = []
    if args.files:
        for f in args.files:
            problems.extend(verify_file(f))
    else:
        problems = verify_dir(os.path.join(resolve_home(args.home), "audit"))
    for p in problems:
        print(p)
    if not problems:
        print("haistack-guard: audit chain OK")
    return 1 if problems else 0


def cmd_kill_switch(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    if args.action == "status":
        try:
            ctx = _ctx(args)
            reason = kill_switch_reason(ctx)
        except PolicyError:
            reason = "policy missing (the guard fails closed)"
        print("ON: %s" % reason if reason else "off")
        return 0
    folder = system_dir() if args.system else home
    os.makedirs(folder, exist_ok=True)
    marker = os.path.join(folder, "KILL")
    with open(marker, "w", encoding="utf-8") as f:
        f.write((args.reason or "kill switch turned on") + "\n")
    print("kill switch ON: %s. Only a human turns it off, by deleting this file after review." % marker)
    return 0


def cmd_session(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    state = SessionState(home, safe_session_id(args.session, "claude"))
    if args.action == "status":
        print(json.dumps(state.load(), indent=2, sort_keys=True))
        return 0
    state.reset()
    print("session %s reset. Record why in the incident issue." % args.session)
    return 0


def cmd_mcp_proxy(args: argparse.Namespace) -> int:
    from .mcp_proxy import Proxy, load_pins
    command = [c for c in args.command if c != "--"]
    if not command:
        sys.stderr.write("haistack-guard mcp-proxy: give the server command after --\n")
        return 2
    ctx = _ctx(args, "mcp-proxy", "mcp-proxy-" + args.server)
    pins_path = args.pins or os.path.join(os.path.dirname(ctx.policy_path), "mcp-pins.json")
    proxy = Proxy(ctx, args.server, load_pins(pins_path), ask_as=args.ask_as, code_mode=args.code_mode)
    return proxy.run(command, sys.stdin.buffer, sys.stdout.buffer)


def cmd_mcp_pin(args: argparse.Namespace) -> int:
    from .mcp_proxy import pin_tools
    command = [c for c in args.command if c != "--"]
    pins = pin_tools(args.server, command, timeout=args.timeout)
    print(json.dumps(pins, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="haistack-guard", description="haistack guard for AI coding agents")
    p.add_argument("--version", action="version", version="haistack-guard " + __version__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--policy", help="path to guard-policy.json (managed hooks always pass this)")
    common.add_argument("--home", help="guard state and audit folder (default ~/.haistack)")
    sub = p.add_subparsers(dest="cmd", required=True)

    h = sub.add_parser("hook", parents=[common], help="run as a Claude Code or Kiro hook")
    h.add_argument("engine", choices=["claude", "kiro"])
    h.add_argument("event", choices=["pre", "post", "prompt", "session-start", "session-end"])
    h.set_defaults(fn=cmd_hook)

    c = sub.add_parser("check", parents=[common], help="dry-run the policy for one tool call")
    c.add_argument("--engine", default="claude", choices=["claude", "kiro"])
    c.add_argument("--tool", required=True)
    c.add_argument("--input", help="tool input as JSON")
    c.add_argument("--cwd")
    c.add_argument("--tainted", action="store_true")
    c.set_defaults(fn=cmd_check)

    s = sub.add_parser("scan", help="scan text or files for secrets or injection")
    s.add_argument("what", choices=["secrets", "injection"])
    s.add_argument("paths", nargs="*")
    s.add_argument("--stdin", action="store_true")
    s.add_argument("--exclude", action="append", help="glob of files to skip (repeatable)")
    s.add_argument("--fail-on", default="medium", choices=["low", "medium", "high"])
    s.add_argument("--format", default="text", choices=["text", "json"])
    s.set_defaults(fn=cmd_scan)

    a = sub.add_parser("audit", parents=[common], help="audit log tools")
    a.add_argument("action", choices=["verify"])
    a.add_argument("files", nargs="*")
    a.set_defaults(fn=cmd_audit_verify)

    k = sub.add_parser("kill-switch", parents=[common], help="show or turn on the local kill switch")
    k.add_argument("action", choices=["status", "on"])
    k.add_argument("--system", action="store_true", help="write the machine-wide marker (needs admin)")
    k.add_argument("--reason")
    k.set_defaults(fn=cmd_kill_switch)

    se = sub.add_parser("session", parents=[common], help="show or reset a session's guard state (humans only)")
    se.add_argument("action", choices=["status", "reset"])
    se.add_argument("--session", required=True)
    se.set_defaults(fn=cmd_session)

    m = sub.add_parser("mcp-proxy", parents=[common], help="run an MCP server behind the guard")
    m.add_argument("--server", required=True, help="server name as in the policy")
    m.add_argument("--pins", help="pins file (default: mcp-pins.json next to the policy)")
    m.add_argument("--ask-as", default="deny", choices=["allow", "deny"],
                   help="what to do with ask decisions; pass allow only when a PreToolUse hook already asked a human")
    m.add_argument("--code-mode", action="store_true",
                   help="the client is a script: only tools that read, a server with a read-only key, and limits")
    m.add_argument("command", nargs=argparse.REMAINDER)
    m.set_defaults(fn=cmd_mcp_proxy)

    mp = sub.add_parser("mcp-pin", parents=[common], help="print tool pins of an MCP server for review")
    mp.add_argument("--server", required=True)
    mp.add_argument("--timeout", type=float, default=60.0)
    mp.add_argument("command", nargs=argparse.REMAINDER)
    mp.set_defaults(fn=cmd_mcp_pin)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except PolicyError as exc:
        sys.stderr.write("haistack-guard: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
