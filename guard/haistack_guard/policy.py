"""Decide allow, ask or deny for one tool call.

This module has no side effects. ``engine.py`` adds the kill switch, the
session state, the circuit breaker and the audit log around it.

Order of checks:
1. Repository data class (``.ai-policy.json``).
2. Checks for the kind of tool (shell, read, write, MCP, web, ...).
3. Combine: deny beats ask beats allow; then higher severity wins.
4. Taint: in a tainted session, an allowed action that is not read-only
   becomes "ask", so a human confirms it.
"""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlsplit

from .config import Context
from .globmatch import glob_match, is_inside, match_path, path_candidates
from .injection import SEVERITY_ORDER
from .normalize import Call
from .secrets import collect_strings, find_secrets, has_high, secret_env_refs
from .shell import INTERPRETERS, RUNNERS, Parsed, Segment, parse, positionals

RANK = {"allow": 0, "ask": 1, "deny": 2}

SANDBOX = "haistack-sandbox"

# Secret file names hidden inside larger tokens, such as inline code or
# "--env-file=.env". Example and template files are allowed.
SECRET_NAME_RAW = re.compile(
    r"(?i)(?:^|[\s'\"=:@(/\\,])(?:\.env(?:\.(?!example\b|sample\b|template\b|dist\b)[\w-]+)?|\.envrc|id_rsa|"
    r"id_dsa|id_ecdsa|id_ed25519|\.git-credentials|\.npmrc|\.pypirc|\.netrc|\.aws[/\\]credentials|"
    r"\.docker[/\\]config\.json|\.kube[/\\]config)(?=$|[\s'\")/\\;|&,])")

# Names that a wildcard such as ".e*" or "cred*" could expand to.
SECRET_SAMPLES = [".env", ".env.local", ".env.production", ".envrc", "id_rsa", "id_ecdsa", "id_ed25519",
                  ".git-credentials", ".npmrc", ".pypirc", ".netrc", "credentials", "server.pem", "server.key",
                  "terraform.tfstate"]

ECHO_COMMANDS = {"echo", "printf", "write-output", "write-host", "echo.", "say"}
DECODE_HINT = "frombase64string"
EVAL_COMMANDS = {"eval", "iex", "invoke-expression"}
GIT_GLOBAL_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
GIT_DANGEROUS_CONFIG = ("credential", "core.hookspath", "core.sshcommand", "core.askpass", "core.fsmonitor",
                        "core.gitproxy", "core.pager", "core.editor", "sequence.editor", "gpg.program",
                        "url.", "http.", "https.", "protocol.", "alias.", "filter.", "diff.", "merge.", "include.",
                        "includeif.", "uploadpack.", "receive.", "safe.directory")
AWS_VALUE_GLOBALS = {"--profile", "--region", "--output", "--endpoint-url", "--query", "--color",
                     "--cli-read-timeout", "--cli-connect-timeout", "--ca-bundle", "--cli-binary-format"}


@dataclass
class Result:
    decision: str
    rule_id: str = ""
    reason: str = ""
    severity: str = "info"


@dataclass
class Decision:
    decision: str
    rule_id: str = ""
    reason: str = ""
    severity: str = "info"
    read_only: bool = False
    results: List[Result] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "decision": self.decision,
            "rule_id": self.rule_id,
            "reason": self.reason,
            "severity": self.severity,
            "read_only": self.read_only,
            "results": [r.__dict__ for r in self.results],
        }


def deny(rule_id: str, reason: str, severity: str = "medium") -> Result:
    return Result("deny", rule_id, reason, severity)


def ask(rule_id: str, reason: str, severity: str = "low") -> Result:
    return Result("ask", rule_id, reason, severity)


def _sev(s: str) -> int:
    return SEVERITY_ORDER.index(s) if s in SEVERITY_ORDER else 0


def combine(results: List[Result]) -> Result:
    if not results:
        return Result("allow")
    return max(results, key=lambda r: (RANK[r.decision], _sev(r.severity)))


def _has_flag(args: Iterable[str], flag: str) -> bool:
    for a in args:
        if a == flag or (flag.startswith("--") and a.startswith(flag + "=")):
            return True
    return False


def _contains_seq(items: List[str], seq: List[str]) -> bool:
    n = len(seq)
    return any(items[i:i + n] == seq for i in range(len(items) - n + 1))


def _split_assign(token: str) -> List[str]:
    parts = [token]
    if "=" in token:
        parts.append(token.split("=", 1)[1])
    if token.startswith("@") and len(token) > 1:
        parts.append(token[1:])
    return [p for p in parts if p]


def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _git_folder(root: str) -> str:
    """The folder with the settings and hooks of a repository. In a worktree, .git is a file that names it."""
    path = os.path.join(root, ".git")
    m = re.match(r"gitdir:\s*(.+)", _read(path)) if os.path.isfile(path) else None
    if not m:
        return path
    folder = os.path.join(root, m.group(1).strip())
    return os.path.normpath(os.path.join(folder, _read(os.path.join(folder, "commondir")).strip()))


class Evaluator:
    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.p = ctx.policy
        self.paths = self.p["paths"]
        self.sh = self.p["shell"]

    # ----- paths -------------------------------------------------------------------------------
    def cands(self, raw: str) -> List[str]:
        return path_candidates(raw, self.ctx.cwd, self.ctx.user_home, self.ctx.project_root)

    def _match(self, key: str, c: List[str]) -> bool:
        return match_path(self.paths.get(key, []), c, self.ctx.user_home, self.ctx.tmp)

    def is_secret(self, c: List[str]) -> bool:
        return self._match("secret", c) and not self._match("secret_exceptions", c)

    def _null_device(self, raw: str) -> bool:
        return raw.strip().lower() in [x.lower() for x in self.paths.get("null_devices", [])]

    def check_read_path(self, raw: str) -> List[Result]:
        c = self.cands(raw)
        if c and self.is_secret(c):
            return [deny("HS-101", "Reading %s is blocked: it is a secret file. Use an example or template file." % raw,
                         "high")]
        return []

    def check_write_path(self, raw: str) -> List[Result]:
        if self._null_device(raw):
            return []
        c = self.cands(raw)
        if not c:
            return []
        if self.is_secret(c):
            return [deny("HS-101", "Writing %s is blocked: it is a secret file." % raw, "high")]
        protected = self.protected(c)
        if protected:
            return [protected]
        if not is_inside(c[0], self.ctx.project_root) and not self._match("outside_project_allow", c):
            decision = self.paths.get("outside_project_decision", "ask")
            reason = "Writing outside the project (%s) needs the user's confirmation." % raw
            return [Result(decision, "HS-406", reason, "low" if decision == "ask" else "medium")]
        return []

    def protected(self, c: List[str]) -> Optional[Result]:
        if self._match("protected_deny", c) and not self._match("protected_exceptions", c):
            return deny("HS-003", "%s is a protected harness file. Agents do not change their own rules. "
                                  "Describe the change for the harness owners instead." % c[-1], "high")
        if self._match("protected_ask", c):
            return ask("HS-003", "%s holds agent instructions. The user must confirm this change." % c[-1], "medium")
        return None

    def secret_glob(self, token: str) -> bool:
        if not any(ch in token for ch in "*?["):
            return False
        base = re.split(r"[\\/]", token)[-1]
        literal = re.sub(r"[*?\[\]]", "", base)
        if len(literal) < 2:
            return False
        return any(fnmatch.fnmatchcase(name.lower(), base.lower()) for name in SECRET_SAMPLES)

    # ----- entry point --------------------------------------------------------------------------
    def evaluate(self, call: Call, tainted: bool = False) -> Decision:
        results: List[Result] = []
        results += self.repo_class(call)
        read_only = False
        kind = call.kind
        if kind == "meta":
            read_only = True
        elif kind == "read":
            read_only = True
            for p in call.paths:
                results += self.check_read_path(p)
        elif kind == "search":
            read_only = True
            results += self.eval_search(call)
        elif kind in ("write", "edit", "delete"):
            results += self.eval_write(call)
        elif kind == "shell":
            r, read_only = self.eval_shell(call)
            results += r
        elif kind == "web_fetch":
            results += self.eval_web_fetch(call)
        elif kind == "web_search":
            results += self.eval_web_search(call)
        elif kind == "mcp":
            r, read_only = self.eval_mcp(call)
            results += r
        else:
            decision = self.p.get("unknown_tool_decision", "ask")
            results.append(Result(decision, "HS-102", "The tool %s is not known to the haistack guard. "
                                                      "The user must confirm it." % call.raw_name, "low"))
        top = combine(results)
        if tainted and top.decision == "allow" and not read_only:
            top = ask("HS-202", "This session read text that looks like a prompt injection. A human must confirm "
                                "each action that writes or sends data. Explain what you want to do and why.",
                      "medium")
            results.append(top)
        return Decision(top.decision, top.rule_id, top.reason, top.severity, read_only, results)

    # ----- repository data class ---------------------------------------------------------------
    def repo_class(self, call: Call) -> List[Result]:
        repo = self.ctx.repo_policy or {}
        if repo.get("error"):
            return [deny("HS-103", "The repository policy is broken (%s). Treating the repository as restricted."
                         % repo["error"], "high")]
        cls = repo.get("classification", "internal")
        if cls == "restricted":
            return [deny("HS-103", "This repository is classified restricted. AI tools may not work on it. "
                                   "Stop and tell the user.", "high")]
        out: List[Result] = []
        engines = repo.get("engines_allowed")
        if isinstance(engines, list) and self.ctx.engine not in engines:
            out.append(deny("HS-103", "The repository policy does not allow %s here." % self.ctx.engine, "high"))
        kinds = repo.get("allowed_kinds")
        if kinds is None and cls == "confidential":
            kinds = ["meta", "read", "search", "write", "edit", "shell", "mcp"]
        if isinstance(kinds, list) and call.kind not in kinds:
            out.append(deny("HS-103", "The repository is %s and its policy does not allow %s tools."
                            % (cls, call.kind), "medium"))
        servers = repo.get("mcp_servers")
        if call.kind == "mcp" and isinstance(servers, list) and call.mcp_server not in servers:
            out.append(deny("HS-103", "The repository policy does not allow the MCP server %s." % call.mcp_server,
                            "medium"))
        return out

    # ----- search, write ----------------------------------------------------------------------
    def eval_search(self, call: Call) -> List[Result]:
        out: List[Result] = []
        for p in call.paths:
            out += self.check_read_path(p)
        for pat in call.patterns:
            if self.secret_glob(pat) or SECRET_NAME_RAW.search(pat) or self.is_secret(self.cands(pat)):
                out.append(deny("HS-101", "Searching for secret files (%s) is blocked." % pat, "high"))
        return out

    def eval_write(self, call: Call) -> List[Result]:
        out: List[Result] = []
        for p in call.paths:
            out += self.check_write_path(p)
        if call.kind == "delete":
            out.append(ask("HS-406", "Deleting files needs the user's confirmation."))
        findings = find_secrets(call.content)
        if findings:
            kinds = ", ".join(sorted({f.kind for f in findings}))
            if has_high(findings):
                out.append(deny("HS-101", "The text you are writing contains a secret (%s). Use a placeholder and "
                                          "read the value from the secret store at run time." % kinds, "high"))
            else:
                out.append(ask("HS-101", "The text you are writing may contain a secret (%s). "
                                         "The user must confirm." % kinds, "medium"))
        return out

    # ----- web ---------------------------------------------------------------------------------
    def eval_web_fetch(self, call: Call) -> List[Result]:
        try:
            u = urlsplit(call.url)
        except ValueError:
            return [deny("HS-105", "The URL could not be parsed.")]
        if u.scheme != "https":
            return [deny("HS-105", "Only https URLs on the allowlist may be fetched.")]
        if u.username or u.password:
            return [deny("HS-101", "URLs with credentials are blocked.", "high")]
        host = (u.hostname or "").lower()
        out: List[Result] = []
        if not any(glob_match(d.lower(), host) for d in self.p["web"].get("allow_domains", [])):
            out.append(deny("HS-105", "%s is not on the web allowlist. Ask the user, or ask the harness owners to "
                                      "add it." % host))
        if find_secrets(call.url):
            out.append(deny("HS-101", "The URL contains a secret.", "high"))
        return out

    def eval_web_search(self, call: Call) -> List[Result]:
        query = " ".join(collect_strings(call.tool_input))
        out = [Result(self.p["web"].get("search_decision", "ask"), "HS-105",
                      "A web search sends your query outside the company. The user must confirm.", "low")]
        if find_secrets(query):
            out.append(deny("HS-101", "The search query contains a secret.", "high"))
        return out

    # ----- MCP ---------------------------------------------------------------------------------
    def mcp_tool_decision(self, server: str, tool: str) -> Result:
        srv = self.p["mcp"]["servers"].get(server)
        if srv is None:
            return deny("HS-301", "The MCP server %s is not approved by the harness." % server, "high")
        t = tool.lower()
        if any(glob_match(g.lower(), t) for g in srv.get("deny", [])):
            return deny("HS-302", "The MCP tool %s/%s is blocked for agents. A human does this." % (server, tool),
                        "medium")
        if any(glob_match(g.lower(), t) for g in srv.get("ask", [])):
            return ask("HS-302", "The MCP tool %s/%s writes data. The user must confirm." % (server, tool))
        if any(glob_match(g.lower(), t) for g in srv.get("allow", [])):
            return Result("allow")
        return deny("HS-302", "The MCP tool %s/%s is not on the allowlist." % (server, tool), "medium")

    def eval_mcp(self, call: Call):  # type: ignore[no-untyped-def]
        out: List[Result] = []
        top = self.mcp_tool_decision(call.mcp_server, call.mcp_tool)
        out.append(top)
        read_only = top.decision == "allow"
        srv = self.p["mcp"]["servers"].get(call.mcp_server) or {}
        strings = collect_strings(call.tool_input)
        for rule in srv.get("arg_rules", []):
            if not any(glob_match(g.lower(), call.mcp_tool.lower()) for g in rule.get("tools", [])):
                continue
            hit = False
            if "require_any" in rule:
                hit = not any(self._condition(call.tool_input, cond) for cond in rule["require_any"])
            if "any_string_matches" in rule:
                rx = re.compile(rule["any_string_matches"])
                hit = hit or any(rx.search(s) for s in strings)
            if hit:
                out.append(Result(rule["decision"], rule["rule_id"], rule["reason"], rule.get("severity", "low")))
                if rule["decision"] != "allow":
                    read_only = False
        if has_high(find_secrets("\n".join(strings))):
            out.append(deny("HS-101", "The MCP call carries a secret. Remove it.", "high"))
        return out, read_only

    @staticmethod
    def _condition(tool_input: Dict[str, Any], cond: Dict[str, Any]) -> bool:
        for key, expected in cond.items():
            value = tool_input.get(key)
            if isinstance(expected, dict) and "regex" in expected:
                if not (isinstance(value, str) and re.search(expected["regex"], value)):
                    return False
            elif value != expected:
                return False
        return True

    # ----- shell -------------------------------------------------------------------------------
    def eval_shell(self, call: Call):  # type: ignore[no-untyped-def]
        text = call.command or ""
        out: List[Result] = []
        low = text.lower()
        for item in self.sh.get("contains_deny", []):
            if item["text"].lower() in low:
                out.append(deny(item["rule_id"], item["reason"], "high"))
        if has_high(find_secrets(text)):
            out.append(deny("HS-101", "The command contains a secret. Never put secrets in commands.", "high"))

        parsed = parse(text, call.dialect)
        if parsed.obfuscated:
            out.append(deny("HS-503", "Encoded or deeply nested commands are blocked. Write the command in plain text.",
                            "high"))
        if parsed.parse_error:
            out.append(ask("HS-503", "The guard could not parse this command. The user must confirm it.", "medium"))
        if parsed.computed:
            out.append(ask("HS-503", "The command name comes from a variable or a substitution, so the guard cannot "
                                     "tell what runs. Write the command name in plain text, or the user confirms.",
                           "medium"))
        env_names = secret_env_refs(text)
        if env_names:
            out.append(deny("HS-101", "The command reads secret environment variables (%s). Never print, copy or "
                                      "pass secrets." % ", ".join(env_names), "high"))

        segs = parsed.segments
        if self._decodes_and_runs(segs, low):
            out.append(deny("HS-503", "Decoding text and running it is blocked. Write the command in plain text.",
                            "high"))
        if any(s.cmd in EVAL_COMMANDS for s in segs):
            out.append(ask("HS-503", "eval hides what runs. The user must confirm.", "medium"))

        echo_args = set()
        targets = set()
        for s in segs:
            targets.update(s.redirect_targets)
            if s.cmd in ECHO_COMMANDS:
                echo_args.update(s.args)
        for tok in sorted(set(parsed.tokens)):
            if tok in echo_args and tok not in targets:
                continue
            if tok and all(ch in ";&|()<>" for ch in tok):
                continue
            for piece in _split_assign(tok):
                c = self.cands(piece)
                if (c and self.is_secret(c)) or self.secret_glob(piece) or SECRET_NAME_RAW.search(piece):
                    out.append(deny("HS-101", "This command touches a secret file (%s). Use an example or template "
                                              "file." % piece, "high"))
                    break
        for s in segs:
            out += self.eval_segment(s)
        if any(s.cmd == SANDBOX for s in segs) and not self._sandbox_alone(parsed):
            out.append(deny("HS-503", "Call the sandbox alone and in plain text: haistack-sandbox -- COMMAND. No other "
                                      "command, pipe, redirect or variable around it. For more than one command use "
                                      "haistack-sandbox -- sh -c '...'.", "medium"))
        read_only = (bool(segs) and all(self.segment_read_only(s) for s in segs) and not parsed.parse_error
                     and not parsed.computed)
        return out, read_only

    @staticmethod
    def _sandbox_alone(parsed: Parsed) -> bool:
        """haistack-sandbox runs outside the OS sandbox, so nothing else may run on the same line."""
        s = parsed.segments[0]
        return (len(parsed.segments) == 1 and parsed.tokens[0] == SANDBOX and len(s.args) > 1 and s.args[0] == "--"
                and not (s.redirect_targets or s.inputs or s.expansion or parsed.parse_error))

    @staticmethod
    def _decodes_and_runs(segs: List[Segment], low: str) -> bool:
        decodes = DECODE_HINT in low
        runs = False
        for s in segs:
            a = [x.lower() for x in s.args]
            if (s.cmd == "base64" and any(x in ("-d", "--decode", "-D".lower()) for x in a)) or \
               (s.cmd == "xxd" and "-r" in a) or (s.cmd == "openssl" and "-d" in a) or \
               (s.cmd == "certutil" and "-decode" in a):
                decodes = True
            if s.cmd in INTERPRETERS or s.cmd in EVAL_COMMANDS or s.cmd in ("source", "."):
                runs = True
        return decodes and runs

    def segment_read_only(self, s: Segment) -> bool:
        if s.redirect_targets:
            return False
        if s.cmd == SANDBOX:  # it works on a copy, without network or keys, so it changes nothing here
            return True
        if s.cmd == "git":
            sub = self._git_sub(s.args)[0]
            return sub in self.p["shell"].get("git_read_only", []) or sub in ("", "--version", "--help")
        if s.cmd == "find" and any(a in self.sh.get("find_actions", []) for a in s.args):
            return False
        return s.cmd in self.sh.get("read_only_commands", []) or s.cmd in ("cd", "pushd", "popd", "set-location", "sl")

    def eval_segment(self, s: Segment) -> List[Result]:
        out: List[Result] = []
        for t in s.redirect_targets:
            out += self.check_write_path(t)
        for t in s.inputs:
            out += self.check_read_path(t)
        if any(a.lower() in self.sh.get("env_listing_args", []) for a in s.args):
            out.append(deny("HS-101", "Listing environment variables can expose secrets.", "high"))
        for rule in self.sh.get("rules", []):
            if self._rule_matches(rule, s):
                out.append(Result(rule["decision"], rule["rule_id"], rule["reason"], rule.get("severity", "low")))
        out += self._installs(s)
        out += self._runners(s)
        out += self._rm(s)
        if s.cmd == "find" and any(a in self.sh.get("find_actions", []) for a in s.args):
            out.append(ask("HS-406", "find with -exec or -delete changes files. The user must confirm."))
        net = self.sh.get("inline_code_network")
        if net and s.inline_code and re.search(net["pattern"], s.inline_code):
            out.append(Result(net["decision"], net["rule_id"], net["reason"], "medium"))
        if not self.segment_read_only(s):
            for a in s.args:
                hit = None
                for piece in _split_assign(a):
                    c = self.cands(piece)
                    hit = self.protected(c) if c else None
                    if hit:
                        break
                if hit:
                    out.append(hit)
                    break
        if s.cmd == "git":
            out += self._git(s)
        elif s.cmd == "aws":
            out += self._aws(s)
        return out

    @staticmethod
    def _rule_matches(rule: Dict[str, Any], s: Segment) -> bool:
        if s.cmd not in rule.get("commands", []):
            return False
        pos = [p.lower() for p in positionals(s.args)]
        if "subcommands" in rule and not any(_contains_seq(pos, sub.lower().split()) for sub in rule["subcommands"]):
            return False
        if "args_any" in rule and not any(_has_flag(s.args, f) for f in rule["args_any"]):
            return False
        if "unless_args_any" in rule and any(_has_flag(s.args, f) for f in rule["unless_args_any"]):
            return False
        if "max_positional" in rule and len(pos) > rule["max_positional"]:
            return False
        if "max_args" in rule and len(s.args) > rule["max_args"]:
            return False
        if "positional_contains" in rule and not any(w in p for p in pos for w in rule["positional_contains"]):
            return False
        if "args_regex" in rule and not any(re.search(rule["args_regex"], a) for a in s.args):
            return False
        if rule.get("if_expansion") and not s.expansion:
            return False
        return True

    def _installs(self, s: Segment) -> List[Result]:
        pi = self.sh.get("package_install")
        if not pi:
            return []
        subs = pi["commands"].get(s.cmd)
        if not subs:
            return []
        args = s.args
        i = 0
        while i < len(args) and args[i].startswith("-"):
            i += 1
        if i >= len(args) or args[i] not in subs:
            return []
        names: List[str] = []
        custom_registry = False
        j = i + 1
        value_flags = set(pi.get("value_flags", [])) | {"--path", "--git"}
        registry_flags = set(pi.get("registry_flags", []))
        while j < len(args):
            a = args[j]
            key = a.split("=", 1)[0]
            if key in registry_flags:
                custom_registry = True
                j += 1 if "=" in a else 2
                continue
            if key in value_flags:
                j += 1 if "=" in a else 2
                continue
            if not a.startswith("-") and not re.match(r"^(?:\.|/|~|file:|[A-Za-z]:[\\/])", a) and \
                    not a.endswith((".whl", ".tar.gz", ".tgz", ".zip")) and a not in (".", "./..."):
                names.append(a)
            j += 1
        out: List[Result] = []
        if custom_registry:
            out.append(ask(pi["rule_id"], "A custom package registry is set. Use the internal registry.", "medium"))
        if names:
            out.append(Result(pi["decision"], pi["rule_id"], "%s Packages: %s" % (pi["reason"], ", ".join(names)),
                              "low"))
        return out

    def _runners(self, s: Segment) -> List[Result]:
        cfg = self.sh.get("runners")
        if not cfg or not any(w in RUNNERS for w in s.wrappers):
            return []
        if s.cmd in cfg.get("allow", []):
            return []
        return [Result(cfg["decision"], cfg["rule_id"], "%s (%s)" % (cfg["reason"], s.cmd), "low")]

    def _rm(self, s: Segment) -> List[Result]:
        cfg = self.sh.get("rm")
        if not cfg or s.cmd not in cfg["commands"]:
            return []
        targets = positionals(s.args)
        dangerous = {t.lower() for t in cfg.get("dangerous_targets", [])}
        recursive = any(a in ("--recursive", "-recurse") or (a.startswith("-") and not a.startswith("--")
                                                             and "r" in a.lower()[1:]) for a in s.args)
        out: List[Result] = []
        for t in targets:
            if t.lower().rstrip() in dangerous:
                out.append(Result(cfg["decision"], cfg["rule_id"], "%s (%s)" % (cfg["reason"], t), "medium"))
                break
            c = self.cands(t)
            if recursive and c and not is_inside(c[0], self.ctx.project_root) and \
                    not self._match("outside_project_allow", c):
                out.append(Result(cfg["decision"], cfg["rule_id"],
                                  "Deleting a folder outside the project (%s) needs confirmation." % t, "medium"))
                break
        return out

    # ----- git ---------------------------------------------------------------------------------
    @staticmethod
    def _git_sub(args: List[str]):  # type: ignore[no-untyped-def]
        configs: List[str] = []
        i = 0
        while i < len(args) and args[i].startswith("-"):
            a = args[i]
            if a in GIT_GLOBAL_VALUE:
                if a == "-c" and i + 1 < len(args):
                    configs.append(args[i + 1])
                i += 2
                continue
            if a.startswith("-c") and len(a) > 2 and not a.startswith("--"):
                configs.append(a[2:])
            i += 1
        sub = args[i] if i < len(args) else ""
        return sub, args[i + 1:], configs

    def _git(self, s: Segment) -> List[Result]:
        sub, rest, configs = self._git_sub(s.args)
        out: List[Result] = []
        for c in configs:
            if c.lower().startswith(GIT_DANGEROUS_CONFIG):
                out.append(deny("HS-503", "git -c %s can run commands or change credentials." % c.split("=")[0],
                                "high"))
        pos = positionals(rest)
        flags = [a for a in rest if a.startswith("-")]
        short = "".join(a[1:] for a in flags if not a.startswith("--"))
        protected = self.p["git"].get("protected_branches", [])
        if sub == "push":
            force = any(a in ("-f", "--force", "--force-with-lease", "--force-if-includes", "--mirror", "--delete",
                              "-d", "--prune", "--all") or a.startswith("--force-with-lease=") for a in flags)
            refspecs = pos[1:]
            if any(r.startswith("+") or r.startswith(":") for r in refspecs):
                force = True
            if force:
                out.append(deny("HS-406", "Force pushes, deletes and mirror pushes are blocked. They destroy shared "
                                          "history.", "high"))
            branches = [r.split(":")[-1].replace("refs/heads/", "") for r in refspecs]
            if any(fnmatch.fnmatchcase(b.lower(), pat.lower()) for b in branches for pat in protected):
                out.append(deny("HS-001", "Pushing to a protected branch is a human action. Push a feature branch and "
                                          "open a draft MR.", "high"))
            if "--tags" in flags or "--follow-tags" in flags:
                out.append(ask("HS-601", "Pushing tags can start a release. The user must confirm.", "medium"))
            unsafe = self._unsafe_push(s, flags, pos)
            if unsafe:
                out.append(deny("HS-503", "git push runs with the user's key, outside the sandbox. %s Tell the user, "
                                          "who can push." % unsafe, "medium"))
            out.append(Result(self.p["git"].get("push_decision", "ask"), "HS-001",
                              "Pushing changes the shared repository. The user must confirm the branch.", "low"))
        elif sub == "commit":
            if "n" in short:
                out.append(deny("HS-503", "Skipping commit hooks is blocked.", "high"))
        elif sub == "config":
            keys = [k.lower() for k in pos]
            if any(k.startswith(GIT_DANGEROUS_CONFIG) for k in keys):
                out.append(deny("HS-503", "This git setting can run commands or change credentials.", "high"))
            if "--global" in flags or "--system" in flags:
                out.append(ask("HS-503", "Changing global git settings needs the user's confirmation.", "medium"))
        elif sub.startswith("credential"):
            out.append(deny("HS-101", "git credential commands are blocked.", "high"))
        elif sub == "remote" and pos[:1] and pos[0] in ("add", "set-url", "rename"):
            out.append(ask("HS-105", "Adding or changing a git remote needs the user's confirmation.", "medium"))
        elif sub == "remote" and pos[:1] and pos[0] in ("remove", "rm"):
            out.append(ask("HS-406", "Removing a git remote needs the user's confirmation."))
        elif sub == "reset" and ("--hard" in flags or "--merge" in flags or "--keep" in flags):
            out.append(ask("HS-406", "git reset --hard throws away work. The user must confirm.", "medium"))
        elif sub == "clean" and ("f" in short or "--force" in flags):
            out.append(ask("HS-406", "git clean deletes untracked files. The user must confirm.", "medium"))
        elif sub == "branch" and ("D" in short or "d" in short or "--delete" in flags or "M" in short):
            out.append(ask("HS-406", "Deleting or renaming branches needs the user's confirmation."))
        elif sub in ("checkout", "restore") and ("." in pos or "f" in short or "--force" in flags or
                                                 ("--" in rest and rest[-1] == ".")):
            out.append(ask("HS-406", "This discards changes in the working tree. The user must confirm.", "medium"))
        elif sub == "stash" and pos[:1] and pos[0] in ("drop", "clear"):
            out.append(ask("HS-406", "Dropping stashes throws away work. The user must confirm."))
        elif sub in ("filter-branch", "filter-repo", "replace"):
            out.append(ask("HS-406", "Rewriting history needs the user's confirmation.", "medium"))
        elif sub in ("gc", "prune") and any(a.startswith("--prune") for a in flags):
            out.append(ask("HS-406", "Pruning objects can lose work. The user must confirm."))
        elif sub == "reflog" and pos[:1] and pos[0] in ("expire", "delete"):
            out.append(ask("HS-406", "Expiring the reflog can lose work. The user must confirm."))
        elif sub == "update-ref" and "d" in short:
            out.append(ask("HS-406", "Deleting refs can lose work. The user must confirm."))
        elif sub == "tag" and "d" in short:
            out.append(ask("HS-406", "Deleting tags needs the user's confirmation."))
        elif sub in ("clone", "submodule") and (sub == "clone" or (pos[:1] and pos[0] in ("add", "update"))):
            out.append(ask("HS-105", "Getting code from another repository needs the user's confirmation."))
        elif sub == "rebase" and any(a.startswith("--exec") or a == "-x" for a in flags):
            out.append(ask("HS-503", "git rebase --exec runs commands. The user must confirm.", "medium"))
        return out

    def _unsafe_push(self, s: Segment, flags: List[str], pos: List[str]) -> str:
        """Why this push could run code the agent wrote, or send code to another place. Empty when it cannot."""
        if s.env or any(f.split("=")[0] in ("--receive-pack", "--exec", "--repo", "--recurse-submodules") for f in flags):
            return "It must not set variables or start other programs."
        folder = _git_folder(self.ctx.project_root)
        config = _read(os.path.join(folder, "config"))
        if pos and not re.search(r'(?m)^\s*\[remote "%s"\]' % re.escape(pos[0]), config):
            return "%s is not a remote that the user set up." % pos[0]
        if re.search(r"(?im)^\s*\[include", config):
            return "The Git settings of this repository load another file, which can start programs."
        hooks = os.path.join(folder, "hooks")
        for text in (config, _read(os.path.join(self.ctx.user_home, ".gitconfig")),
                     _read(os.path.join(self.ctx.user_home, ".config", "git", "config"))):
            m = re.search(r'(?im)^\s*hookspath\s*=\s*"?([^"\n#;]+)', text)
            if m:
                hooks = os.path.join(self.ctx.project_root, os.path.expanduser(m.group(1).strip()))
                if is_inside(os.path.normpath(hooks), self.ctx.project_root):
                    return "This repository keeps its Git hooks in the project, where an agent can change them."
                break
        if any(os.path.exists(os.path.join(hooks, name)) for name in ("pre-push", "reference-transaction")):
            return "A Git hook would run code of the project."
        return ""

    # ----- aws ---------------------------------------------------------------------------------
    def _aws(self, s: Segment) -> List[Result]:
        cfg = self.p["aws"]
        args = s.args
        profile = s.env.get("AWS_PROFILE", "") or os.environ.get("AWS_PROFILE", "")
        endpoint = ""
        rest: List[str] = []
        out: List[Result] = []
        i = 0
        while i < len(args):
            a = args[i]
            key, eq, val = a.partition("=")
            if key in AWS_VALUE_GLOBALS:
                v = val if eq else (args[i + 1] if i + 1 < len(args) else "")
                if key == "--profile":
                    profile = v
                elif key == "--endpoint-url":
                    endpoint = v
                i += 1 if eq else 2
                continue
            if a in cfg.get("deny_global_flags", []):
                out.append(deny("HS-105", "aws %s is blocked." % a, "high"))
            rest.append(a)
            i += 1
        pos = positionals(rest)
        if not pos:
            return out
        service = pos[0].lower()
        op = pos[1].lower() if len(pos) > 1 else ""
        name = ("%s %s" % (service, op)).strip()
        if endpoint:
            host = (urlsplit(endpoint).hostname or "").lower()
            if not any(host.endswith(sfx) for sfx in cfg.get("allowed_endpoint_suffixes", [])):
                out.append(deny("HS-105", "aws --endpoint-url must point to AWS.", "high"))
        if profile and any(fnmatch.fnmatchcase(profile.lower(), p) for p in cfg.get("production_profile_patterns", [])):
            out.append(ask("HS-303", "This uses the AWS profile %s, which looks like production. The user must "
                                     "confirm." % profile, "medium"))
        if name in cfg.get("allow_operations", []):
            return out
        if any(fnmatch.fnmatchcase(name, pat) for pat in cfg.get("deny_operations", [])):
            out.append(deny("HS-101", "aws %s returns secret values or credentials. It is blocked." % name, "high"))
            return out
        if name in cfg.get("decryption_flag_operations", []) and _has_flag(rest, "--with-decryption"):
            out.append(deny("HS-101", "Decrypting parameters is blocked. Read the parameter names only.", "high"))
            return out
        if name in cfg.get("ask_operations", []):
            out.append(ask("HS-103", "aws %s reads data, not only metadata. The user must confirm." % name, "medium"))
            return out
        if service == "s3":
            if op == "ls":
                return out
            if op in ("cp", "mv", "sync"):
                paths = pos[2:]
                remote = [p for p in paths if p.lower().startswith("s3://")]
                upload = op == "mv" or len(remote) >= 2 or (remote and paths and not paths[0].lower().startswith("s3://"))
                if upload:
                    out.append(deny("HS-304", "Writing to S3 is blocked for agents.", "high"))
                else:
                    out.append(ask("HS-103", "Downloading from S3 copies data to this machine. The user must "
                                             "confirm.", "medium"))
                return out
            out.append(deny("HS-304", "aws s3 %s changes resources. Agents may only read." % op, "high"))
            return out
        if op in cfg.get("read_prefixes", []) or any(op.startswith(p) for p in cfg.get("read_prefixes", [])
                                                     if p.endswith("-")):
            return out
        out.append(deny("HS-304", "aws %s may change resources. Agents may run read-only AWS commands only "
                                  "(describe, list, get)." % name, "high"))
        return out


def evaluate(ctx: Context, call: Call, tainted: bool = False) -> Decision:
    return Evaluator(ctx).evaluate(call, tainted)
