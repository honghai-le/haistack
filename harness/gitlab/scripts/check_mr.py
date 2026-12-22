#!/usr/bin/env python3
"""haistack checks for AI-assisted merge requests (runs in GitLab CI).

The checks are deterministic. They do not ask a model anything.

    python3 check_mr.py [--issue-check required|warn|off] [--max-lines 400]
                        [--registry npm.example.com] [--ai-account ai-bot]
                        [--labels labels.json] [--report haistack-mr-report.json]

The linked issue must show that people accepted it, approved its spec and approved
its design (HS-005). board.py reads that from the label events of the issue. Bugs and
chores need only the first one, unless the MR changes a file that matches
``critical_paths`` in the repository's .ai-policy.json.

The test cases of the issue must be newer than the approval of its spec (HS-402). If they
are missing or old, the check warns, and the code owners decide.

Exit codes: 0 pass, 1 a blocking rule failed, 3 only warnings (the CI job
uses ``allow_failure: exit_codes: [3]`` so warnings show without blocking).

A human can override a blocking finding by adding the label
``haistack-override-<rule id>``. The override counts only when the GitLab API
shows that a person who is not the MR author and not an AI account added it.
GitLab keeps that label event, so the decision has a name on it.

Reads the predefined CI variables of a merge request pipeline. The optional
variable HAISTACK_READ_API_TOKEN (a ``read_api`` token) lets the script read
the full MR description, issue labels and label events.
Standard library and the haistack guard package only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
try:
    import haistack_guard  # noqa: F401  (installed on the runner)
except ImportError:  # running from a checkout of the haistack repository
    sys.path.insert(0, os.path.join(ROOT, "guard"))
from haistack_guard.globmatch import glob_match  # noqa: E402
from haistack_guard.injection import neutralize, scan_text  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board  # noqa: E402

EXIT_OK, EXIT_BLOCK, EXIT_WARN = 0, 1, 3
REPO_POLICY = ".ai-policy.json"
MAX_PAGES = 50
AI_LABEL = "haistack::ai-assisted"
OVERRIDE_PREFIX = board.OVERRIDE_PREFIX

AI_TRAILER = re.compile(
    r"(?im)^(?:AI-Assisted:[ \t]*\S+|Co-Authored-By:.*\b(?:claude|kiro|amazon q|copilot|gitlab duo|codex|gemini|cursor)\b)")
SAME_PROJECT_ISSUE = re.compile(r"(?<![\w/&!#\]])#(\d+)\b")
CROSS_PROJECT_ISSUE = re.compile(r"(?<![\w/])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)#(\d+)\b")
ISSUE_URL = re.compile(r"https?://[^\s/]+/(\S+?)/-/issues/(\d+)\b")
DECISION_PACKET = re.compile(r"(?im)^#{1,6}[ \t]*decision packet")
AC_ID = re.compile(r"\bAC-\d+\b")

DOC_FILES = ["**/*.md", "**/*.rst", "**/*.adoc", "**/*.txt", "docs/**", "**/*.png", "**/*.jpg", "**/*.svg",
             "LICENSE", "**/.gitignore"]
GENERATED = ["**/package-lock.json", "**/yarn.lock", "**/pnpm-lock.yaml", "**/poetry.lock", "**/Cargo.lock",
             "**/go.sum", "**/*.snap", "**/composer.lock", "**/Gemfile.lock"]
DEFAULT_GROUPS = {
    "harness": [".gitlab-ci.yml", "**/*.gitlab-ci.yml", ".gitlab/**", "CODEOWNERS", "**/CODEOWNERS", ".claude/**",
                ".kiro/**", "AGENTS.md", "CLAUDE.md", ".ai-policy.json", ".mcp.json"],
    "tests": ["**/test/**", "**/tests/**", "**/__tests__/**", "**/*_test.*", "**/*.test.*", "**/*.spec.*",
              "**/test_*.py", "**/fixtures/**"],
    "migrations": ["**/migrations/**", "**/migrate/**", "**/db/**", "**/*.sql"],
}

# Added lines that weaken a check (HS-404). Markdown is not checked.
WEAKENING: List[Tuple[str, "re.Pattern[str]"]] = [(d, re.compile(p)) for d, p in [
    ("skipped or focused JavaScript test", r"\b(?:it|test|describe|context)\.(?:skip|only|todo)\s*\(|\bx(?:it|describe|test)\s*\("),
    ("TypeScript check turned off", r"@ts-(?:ignore|nocheck|expect-error)"),
    ("lint rule turned off", r"eslint-disable|tslint:disable|#\s*noqa\b|#\s*pylint:\s*disable|//\s*nolint\b|@SuppressWarnings|#\s*rubocop:disable"),
    ("Python type check turned off", r"#\s*type:\s*ignore"),
    ("skipped Python test", r"@(?:pytest\.mark\.(?:skip|skipif|xfail)|unittest\.skip\w*)|\bpytest\.skip\s*\(|\bself\.skipTest\s*\("),
    ("skipped JVM test", r"@(?:Disabled|Ignore)\b"),
    ("skipped Go test", r"\bt\.Skip(?:f|Now)?\s*\("),
    ("coverage exclusion", r"pragma:\s*no\s*cover|istanbul\s+ignore|c8\s+ignore"),
    ("CI job allowed to fail", r"^\s*allow_failure:\s*true\b"),
    ("test run passes with no tests", r"--passWithNoTests|--no-tests=pass"),
    ("hooks or checks bypassed", r"--no-verify\b|SKIP_TESTS?\s*=\s*(?:1|true)|-DskipTests\b|-Dmaven\.test\.skip"),
]]
# Statements that delete data (HS-604): SQL, and the calls of common migration tools.
DESTROYS = re.compile(r"""(?ix)
    \bdrop\s+(?:table|column|schema|database)\b
  | \balter\s+table\b [^;]*? \bdrop\s+(?!constraint\b|index\b|default\b|not\b|identity\b|expression\b|primary\b|foreign\b|check\b|key\b)
  | \btruncate\s+(?:table\s+|only\s+)*["'`\[]?\w
  | \bdelete\s+from\s+["'`\[]?[\w.]+["'`\]]?\s*(?:;|["'`)]|\Z)
  | \b(?:drop_?(?:table|column|schema|database|collection)(?:s|ifexists)?|remove_?(?:column|field|reference)s?|delete_?model)\b""")
# The part of a migration that takes it back may drop what the first part made.
UNDO_FILE = re.compile(r"(?i)(?:^|[/._-])(?:down|undo|revert|rollback)(?:[/._-]|$)|(?:^|/)U\d[^/]*__")
UNDO_PART = re.compile(r"""(?ix)^\s*(?: --\s*(?:\+\w+\s+|migrate:|//@)?(?:down|undo|rollback)\b
  | (?:(?:module\.)?exports\.|(?:export|async|function|const|public|protected|private|override|static|void|def|self\.)\s*)*(?:down|downgrade)\s*[(=:]
  | def\s+down\s*$)""")
DO_PART = re.compile(r"""(?ix)^\s*(?: --\s*(?:\+\w+\s+|migrate:)?up\b
  | (?:(?:module\.)?exports\.|(?:export|async|function|const|public|protected|private|override|static|void|def|self\.)\s*)*(?:up|upgrade|change)\s*[(=:]
  | def\s+(?:up|change)\s*$)""")
COVERAGE = re.compile(
    r"""(?ix)(--cov-fail-under[=\s]|fail[_-]under\s*=\s*|minimum[_-]?coverage\s*[:=]?\s*|coverage_?threshold\s*[:=]?\s*
    |["']?(?:branches|functions|lines|statements)["']?\s*:\s*)(\d+(?:\.\d+)?)""")
REGISTRY_URL = re.compile(r"""(?:"resolved"\s*:\s*"|resolved\s+"|tarball:\s*|--(?:extra-)?index-url[=\s]+|@\s+)(https?://[^"'\s]+)""")


class Finding:
    def __init__(self, rule: str, level: str, message: str, overridable: bool = True) -> None:
        self.rule, self.level, self.message, self.overridable = rule, level, message, overridable
        self.overridden_by: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {"rule": self.rule, "level": self.level, "message": self.message,
                "overridden_by": self.overridden_by}


# --------------------------------------------------------------------------- GitLab API

class Api:
    """Read-only GitLab API client. Only GET requests exist here."""

    def __init__(self, base: str, token: str,
                 opener: Optional[Callable[[urllib.request.Request], Any]] = None) -> None:
        self.base, self.token = base.rstrip("/"), token
        self.opener = opener or (lambda req: urllib.request.urlopen(req, timeout=30))

    def get(self, path: str) -> Any:
        url, items = self.base + "/" + path.lstrip("/"), None
        for _ in range(MAX_PAGES):
            req = urllib.request.Request(url, headers={"PRIVATE-TOKEN": self.token, "Accept": "application/json"})
            with self.opener(req) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                next_page = resp.headers.get("X-Next-Page", "") if hasattr(resp, "headers") else ""
            if not isinstance(data, list):
                return data
            items = (items or []) + data
            if not next_page:
                return items
            parts = urllib.parse.urlsplit(url)
            query = dict(urllib.parse.parse_qsl(parts.query))
            query["page"] = next_page
            url = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))
        # A cut-off list could hide the event that cancels an approval, so do not guess.
        raise RuntimeError("%s has more than %d pages; a person must check it" % (path.split("?")[0], MAX_PAGES))


def project_ref(path_or_id: str) -> str:
    return urllib.parse.quote(str(path_or_id), safe="")


# --------------------------------------------------------------------------- git

def git(args: Sequence[str], cwd: str) -> str:
    return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, encoding="utf-8", errors="replace").stdout


class Change:
    def __init__(self) -> None:
        self.status: Dict[str, str] = {}
        self.added: Dict[str, List[str]] = {}
        self.removed: Dict[str, List[str]] = {}
        self.counts: Dict[str, int] = {}
        self.messages: List[str] = []


def read_change(cwd: str, base: str, head: str) -> Change:
    ch = Change()
    for line in git(["diff", "--name-status", "--no-renames", base, head], cwd).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            ch.status[parts[-1]] = parts[0][:1]
    for line in git(["diff", "--numstat", "--no-renames", base, head], cwd).splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            ch.counts[parts[2]] = sum(int(x) for x in parts[:2] if x.isdigit())
    old_path = new_path = None
    in_header = False
    diff = git(["diff", "-U0", "--no-color", "--no-renames", "--no-ext-diff", base, head], cwd)
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_header, old_path, new_path = True, None, None
        elif in_header and line.startswith("--- "):
            old_path = line[6:] if line.startswith("--- a/") else None
        elif in_header and line.startswith("+++ "):
            new_path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            in_header = False
        elif not in_header and line.startswith("+") and new_path:
            ch.added.setdefault(new_path, []).append(line[1:])
        elif not in_header and line.startswith("-") and (new_path or old_path):
            ch.removed.setdefault(new_path or old_path or "", []).append(line[1:])
    log = git(["log", "--format=%B%x1e", "%s..%s" % (base, head)], cwd)
    ch.messages = [m.strip() for m in log.split("\x1e") if m.strip()]
    return ch


def matches(path: str, patterns: Sequence[str]) -> bool:
    return any(glob_match(p, path) for p in patterns)


def critical_files(ch: Change, cwd: str, base: str) -> List[str]:
    """Changed files the team marked as critical. The list comes from the target branch, so an MR cannot shorten it."""
    if not git(["ls-tree", "--name-only", base, "--", REPO_POLICY], cwd).strip():
        return []
    patterns = json.loads(git(["show", "%s:%s" % (base, REPO_POLICY)], cwd)).get("critical_paths") or []
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise ValueError("critical_paths in %s must be a list of paths" % REPO_POLICY)
    return sorted(p for p in ch.status if matches(p, patterns))


# --------------------------------------------------------------------------- checks

def issue_refs(description: str, project_path: str) -> List[Tuple[str, str]]:
    refs: List[Tuple[str, str]] = []
    for m in ISSUE_URL.finditer(description):
        refs.append((m.group(1), m.group(2)))
    stripped = ISSUE_URL.sub(" ", description)
    for m in CROSS_PROJECT_ISSUE.finditer(stripped):
        refs.append((m.group(1), m.group(2)))
    stripped = CROSS_PROJECT_ISSUE.sub(" ", stripped)
    for m in SAME_PROJECT_ISSUE.finditer(stripped):
        refs.append((project_path, m.group(1)))
    seen, out = set(), []
    for r in refs:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def is_ai_assisted(labels: Sequence[str], messages: Sequence[str], branch: str) -> bool:
    return AI_LABEL in labels or branch.startswith("ai/") or any(AI_TRAILER.search(m) for m in messages)


def label_adder(events: Sequence[Dict[str, Any]], label: str) -> Optional[str]:
    """Username of the person who last added ``label`` (None if not found)."""
    who = None
    for ev in sorted(events, key=lambda e: str(e.get("created_at", ""))):
        name = ((ev.get("label") or {}).get("name") or "")
        if name != label:
            continue
        if ev.get("action") == "add":
            who = (ev.get("user") or {}).get("username")
        elif ev.get("action") == "remove":
            who = None
    return who


def side_tasks(api: Api, kanban: board.Board, project: Any, issue: Dict[str, Any], iid: Any,
               history: board.History, with_rule: bool = False) -> List[Tuple[Dict[str, Any], str, str]]:
    """Every side task of this card with its state, and the number of its issue ("" when there is none)."""
    out: List[Tuple[Dict[str, Any], str, str]] = []
    labels = issue.get("labels") or []
    for task in kanban.tasks:
        if with_rule and not task.get("rule"):
            continue
        state, number = kanban.task_state(task, history, labels, None, []), ""
        if state == board.MISSING:
            query = {"labels": task["name"], "scope": "all", "per_page": "100"}
            if issue.get("created_at"):  # a side task is never older than its card
                query["created_after"] = issue["created_at"]
            found = api.get("projects/%s/issues?%s" % (project_ref(project), urllib.parse.urlencode(query))) or []
            for other in found:
                if kanban.card_of(task, other.get("title") or "") != int(iid):
                    continue
                events = api.get("projects/%s/issues/%s/resource_label_events?per_page=100" % (project_ref(project), other["iid"]))
                now = kanban.task_state(task, history, labels, other.get("labels") or [], events or [])
                if not number or now == board.READY:
                    state, number = now, "#%s" % other["iid"]
                if state == board.READY:
                    break
        out.append((task, state, number))
    return out


def check_side_tasks(kanban: board.Board, card: str, tasks: Sequence[Tuple[Dict[str, Any], str, str]]) -> List[Finding]:
    """Warnings only: a person reads them before the merge and decides."""
    out: List[Finding] = []
    for task, state, number in tasks:
        what = "%s %s" % (task["title"], card)
        text = {
            board.MISSING: "%s: not written. Write them from the approved spec, in another session than the code" % what,
            board.IN_PROGRESS: "%s: %s is not finished" % (what, number),
            board.OLD: "%s: %s is older than the approval of the spec. Compare it with the new spec, change it, and "
                       "set %s again" % (what, number, kanban.waiting),
        }.get(state)
        if text:
            out.append(Finding(task["rule"], "warn", text))
    return out


def changed_source(ch: Change, groups: Dict[str, List[str]]) -> List[str]:
    return [p for p, s in ch.status.items() if s != "D" and not matches(p, groups["tests"])
            and not matches(p, DOC_FILES) and not matches(p, GENERATED) and not matches(p, groups["harness"])]


def check_change(ch: Change, groups: Dict[str, List[str]], max_lines: int,
                 registries: Sequence[str]) -> List[Finding]:
    out: List[Finding] = []
    harness = sorted(p for p in ch.status if matches(p, groups["harness"]))
    if harness:
        out.append(Finding("HS-003", "block", "harness files changed in an AI-assisted MR: %s. "
                           "Harness changes go through the harness owners." % ", ".join(harness)))

    tests = groups["tests"]
    deleted_tests = sorted(p for p, s in ch.status.items() if s == "D" and matches(p, tests))
    if deleted_tests:
        out.append(Finding("HS-404", "block", "test files deleted: %s" % ", ".join(deleted_tests)))
    source = changed_source(ch, groups)
    changed_tests = [p for p, s in ch.status.items() if s != "D" and matches(p, tests)]
    if source and not changed_tests:
        out.append(Finding("HS-402", "block", "code changed but no test file was added or changed (%s)"
                           % ", ".join(sorted(source)[:10])))

    for path, lines in sorted(ch.added.items()):
        if matches(path, DOC_FILES):
            continue
        for line in lines:
            for what, rx in WEAKENING:
                if rx.search(line):
                    out.append(Finding("HS-404", "block", "%s in %s: %s" % (what, path, line.strip()[:160])))
    for path in sorted(set(ch.removed) | set(ch.added)):
        before = {m.group(1).strip().lower(): float(m.group(2)) for l in ch.removed.get(path, []) for m in COVERAGE.finditer(l)}
        after = {m.group(1).strip().lower(): float(m.group(2)) for l in ch.added.get(path, []) for m in COVERAGE.finditer(l)}
        for key, old in before.items():
            new = after.get(key)
            if new is None or new < old:
                out.append(Finding("HS-404", "block", "coverage gate lowered or removed in %s: %s%s -> %s"
                                   % (path, key, old, "removed" if new is None else new)))

    for path, lines in sorted(ch.added.items()):
        if matches(path, groups["migrations"]) and not matches(path, tests) and not matches(path, DOC_FILES):
            for what in deletes_data(path, lines):
                out.append(Finding("HS-604", "block", "a migration deletes data in %s: %s. Say what is lost and how to get it "
                                   "back; a person decides" % (path, what)))

    size = sum(n for p, n in ch.counts.items() if not matches(p, GENERATED))
    if size > max_lines:
        out.append(Finding("HS-405", "warn", "%d changed lines (limit about %d). Consider splitting the MR."
                           % (size, max_lines)))

    if registries:
        allowed = {r.lower() for r in registries}
        for path, lines in sorted(ch.added.items()):
            for line in lines:
                for m in REGISTRY_URL.finditer(line):
                    host = (urllib.parse.urlsplit(m.group(1)).hostname or "").lower()
                    if host and host not in allowed:
                        out.append(Finding("HS-305", "block", "dependency from a registry that is not approved in %s: %s"
                                           % (path, host)))
    for path, lines in sorted(ch.added.items()):
        for f in scan_text("\n".join(lines)):
            if f.severity == "high":
                out.append(Finding("HS-203", "warn", "text that addresses AI tools in %s (%s): %s"
                                   % (path, f.kind, neutralize(f.snippet))))
    return dedupe(out)


def deletes_data(path: str, lines: Sequence[str]) -> List[str]:
    """What the added lines of a migration delete, without the part that takes the migration back."""
    if UNDO_FILE.search(path):
        return []
    kept, undo = [], False
    for line in lines:
        if UNDO_PART.search(line) or DO_PART.search(line):
            undo = not DO_PART.search(line)
        if not undo:
            kept.append(line)
    return sorted({" ".join(m.group(0).split())[:120] for m in DESTROYS.finditer("\n".join(kept))})


def dedupe(findings: List[Finding]) -> List[Finding]:
    seen, out = set(), []
    for f in findings:
        key = (f.rule, f.level, f.message)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def check_description(description: str, truncated: bool) -> List[Finding]:
    out: List[Finding] = []
    if not DECISION_PACKET.search(description):
        out.append(Finding("HS-002", "warn", "no '## Decision packet' section in the MR description"
                           + (" (the description is truncated; set HAISTACK_READ_API_TOKEN)" if truncated else "")))
    if not AC_ID.search(description):
        out.append(Finding("HS-402", "warn", "the MR description does not map acceptance criteria (AC-1, AC-2 ...) to tests"))
    for f in scan_text(description):
        if f.severity in ("high", "medium"):
            out.append(Finding("HS-203", "warn", "the MR description has text that addresses AI tools (%s): %s"
                               % (f.kind, neutralize(f.snippet))))
    return out


def run_checks(env: Dict[str, str], cwd: str, args: argparse.Namespace, api: Optional[Api],
               groups: Dict[str, List[str]], labels_file: Optional[board.Board] = None) -> Tuple[int, Dict[str, Any]]:
    project_id = env.get("CI_PROJECT_ID", "")
    project_path = env.get("CI_PROJECT_PATH", "")
    iid = env.get("CI_MERGE_REQUEST_IID", "")
    base = env.get("CI_MERGE_REQUEST_DIFF_BASE_SHA", "")
    head = env.get("CI_COMMIT_SHA", "HEAD")
    if not iid or not base:
        print("haistack: not a merge request pipeline; nothing to check")
        return EXIT_OK, {"skipped": "not a merge request pipeline"}
    labels = [l for l in env.get("CI_MERGE_REQUEST_LABELS", "").split(",") if l]
    description = env.get("CI_MERGE_REQUEST_DESCRIPTION", "")
    truncated = env.get("CI_MERGE_REQUEST_DESCRIPTION_IS_TRUNCATED", "").lower() == "true"
    ai_accounts = {a.strip().lower() for a in args.ai_account if a.strip()}
    notes: List[str] = []
    mr: Dict[str, Any] = {}
    if api:
        mr = api.get("projects/%s/merge_requests/%s" % (project_ref(project_id), iid))
        description, truncated = mr.get("description") or "", False
        labels = list(mr.get("labels") or labels)

    ch = read_change(cwd, base, head)
    branch = env.get("CI_MERGE_REQUEST_SOURCE_BRANCH_NAME", "")
    if not is_ai_assisted(labels, ch.messages, branch):
        print("haistack: not an AI-assisted MR (no %s label, ai/ branch or AI commit trailer); AI checks skipped" % AI_LABEL)
        return EXIT_OK, {"ai_assisted": False}

    findings: List[Finding] = []
    if AI_LABEL not in labels:
        findings.append(Finding("HS-004", "block", "AI-assisted work without the label %s" % AI_LABEL))
    if not any(AI_TRAILER.search(m) for m in ch.messages):
        findings.append(Finding("HS-004", "warn", "no commit has the trailer 'AI-Assisted: <tool>'"))
    findings += check_description(description, truncated)
    refs = issue_refs(description, project_path)
    if not refs:
        findings.append(Finding("HS-004", "block", "the MR does not link an issue (for example 'Closes #123')"))
    elif args.issue_check != "off":
        level = "block" if args.issue_check == "required" else "warn"
        if not api:
            findings.append(Finding("HS-005", level, "cannot check who approved the linked issue: set the CI/CD "
                                    "variable HAISTACK_READ_API_TOKEN (read_api)"))
        else:
            kanban = labels_file or board.load()
            author = ((mr.get("author") or {}).get("username") or "")
            critical = critical_files(ch, cwd, base)
            if critical:
                notes.append("critical files changed, so the spec and the design need an approval: " + ", ".join(critical[:10]))
            approved, missing = [], []
            for proj, issue_iid in refs:
                try:
                    issue = api.get("projects/%s/issues/%s" % (project_ref(proj), issue_iid))
                except Exception as exc:  # noqa: BLE001 - report, do not crash
                    notes.append("could not read issue %s#%s: %s" % (proj, issue_iid, exc))
                    continue
                events = api.get("projects/%s/issues/%s/resource_label_events?per_page=100" % (project_ref(proj), issue_iid))
                done, todo = kanban.check(events, issue.get("labels") or [], ai_accounts, author, bool(critical))
                if todo:
                    missing += ["%s#%s %s" % (proj, issue_iid, t) for t in todo]
                else:
                    approved.append("%s#%s: %s" % (proj, issue_iid, ", ".join(done)))
                    if changed_source(ch, groups):
                        history = kanban.replay(events, ai_accounts)
                        try:
                            tasks = side_tasks(api, kanban, proj, issue, issue_iid, history, with_rule=True)
                            findings += check_side_tasks(kanban, "%s#%s" % (proj, issue_iid), tasks)
                        except Exception as exc:  # noqa: BLE001 - this part only warns, so it must not block
                            notes.append("could not read the side tasks of %s#%s: %s" % (proj, issue_iid, exc))
            if approved:
                notes += approved
            else:
                findings += [Finding("HS-005", level, m) for m in missing or ["no linked issue could be read"]]
    findings += check_change(ch, groups, args.max_lines, args.registry)

    overrides = [l for l in labels if l.startswith(OVERRIDE_PREFIX)]
    if overrides:
        if not api:
            notes.append("override labels are ignored without HAISTACK_READ_API_TOKEN: " + ", ".join(overrides))
        else:
            events = api.get("projects/%s/merge_requests/%s/resource_label_events?per_page=100" % (project_ref(project_id), iid))
            author = ((mr.get("author") or {}).get("username") or "").lower()
            for label in overrides:
                rule = label[len(OVERRIDE_PREFIX):]
                who = label_adder(events, label)
                if not who or who.lower() == author or who.lower() in ai_accounts:
                    notes.append("override %s not accepted: it must be added by a person who is not the MR author "
                                 "or an AI account" % label)
                    continue
                for f in findings:
                    if f.rule == rule and f.overridable and f.level == "block":
                        f.overridden_by = who

    blocking = [f for f in findings if f.level == "block" and not f.overridden_by]
    warnings = [f for f in findings if f.level == "warn"]
    for f in findings:
        state = "OVERRIDDEN by @%s" % f.overridden_by if f.overridden_by else f.level.upper()
        print("%-22s %s  %s" % (state, f.rule, f.message))
    for n in notes:
        print("note: " + n)
    if blocking:
        print("\nhaistack: %d blocking finding(s). Fix them, or a person who is not the MR author adds the label "
              "%s<rule id> to accept the risk." % (len(blocking), OVERRIDE_PREFIX))
    elif not findings:
        print("haistack: all AI-assisted MR checks passed")
    code = EXIT_BLOCK if blocking else (EXIT_WARN if warnings else EXIT_OK)
    return code, {"ai_assisted": True, "findings": [f.as_dict() for f in findings], "notes": notes,
                  "merge_request": iid, "commit": head, "exit_code": code}


def load_groups(rulebook: Optional[str]) -> Dict[str, List[str]]:
    groups = {k: list(v) for k, v in DEFAULT_GROUPS.items()}
    path = rulebook or os.path.join(ROOT, "rulebook", "rules.json")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            book = json.load(f)
        for name in groups:
            files = ((book.get("review_groups") or {}).get(name) or {}).get("files")
            if files:
                groups[name] = list(files)
    return groups


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--rulebook", help="rules.json (default: the haistack rulebook next to this script)")
    p.add_argument("--labels", help="labels.json (default: the haistack board labels next to the rulebook)")
    p.add_argument("--issue-check", default="required", choices=["required", "warn", "off"])
    p.add_argument("--max-lines", type=int, default=400)
    p.add_argument("--registry", action="append", default=[], help="approved package registry host (repeatable)")
    p.add_argument("--ai-account", action="append",
                   default=[a for a in os.environ.get("HAISTACK_AI_ACCOUNTS", "").split(",") if a],
                   help="GitLab username of an AI service account (repeatable)")
    p.add_argument("--report", default="haistack-mr-report.json")
    p.add_argument("--cwd", default=".")
    args = p.parse_args(argv)
    env = dict(os.environ)
    token = env.get("HAISTACK_READ_API_TOKEN", "")
    api = Api(env.get("CI_API_V4_URL", ""), token) if token and env.get("CI_API_V4_URL") else None
    try:
        code, report = run_checks(env, args.cwd, args, api, load_groups(args.rulebook), board.load(args.labels))
    except Exception as exc:  # noqa: BLE001 - fail closed with a readable reason
        print("haistack: the MR check failed (%s: %s); failing closed" % (type(exc).__name__, exc))
        code, report = EXIT_BLOCK, {"error": "%s: %s" % (type(exc).__name__, exc)}
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return code


if __name__ == "__main__":
    sys.exit(main())
