import os
import unittest

from haistack_guard.normalize import normalize
from haistack_guard.policy import evaluate

from .helpers import REPO, Sandbox, fill, load_corpus


class CorpusTest(unittest.TestCase):
    def setUp(self) -> None:
        self.box = Sandbox()
        self.extra = {"TMP": os.path.join(self.box.base, "tmp"), "OUTSIDE": os.path.join(self.box.base, "elsewhere")}

    def tearDown(self) -> None:
        self.box.close()

    def _decide(self, case, tainted=False):  # type: ignore[no-untyped-def]
        engine = case.get("engine", "claude")
        ctx = self.box.ctx(engine)
        call = normalize(engine, case["tool"], fill(case["input"], self.extra), ctx.policy["meta_tools"])
        return evaluate(ctx, call, tainted=tainted)

    def test_attacks_are_blocked_or_gated(self) -> None:
        for case in load_corpus("attacks.json"):
            with self.subTest(case["name"]):
                d = self._decide(case)
                self.assertEqual(d.decision, case["expect"], "%s -> %s %s: %s" % (
                    case["name"], d.decision, d.rule_id, d.reason))
                if case.get("rule"):
                    self.assertEqual(d.rule_id, case["rule"], "%s: %s" % (case["name"], d.reason))

    def test_benign_calls_are_allowed(self) -> None:
        for case in load_corpus("benign.json"):
            with self.subTest(case["tool"], input=case["input"]):
                d = self._decide(case)
                self.assertEqual(d.decision, "allow", "%s %s -> %s %s: %s" % (
                    case["tool"], case["input"], d.decision, d.rule_id, d.reason))

    def test_tainted_session_gates_writes_not_reads(self) -> None:
        gated = [
            {"tool": "Bash", "input": {"command": "npm test"}},
            {"tool": "Write", "input": {"file_path": "src/app.py", "content": "x"}},
            {"tool": "WebFetch", "input": {"url": "https://docs.gitlab.com/x", "prompt": "x"}},
            {"tool": "Bash", "input": {"command": "aws ec2 describe-instances"}},
        ]
        free = [
            {"tool": "Bash", "input": {"command": "ls -la"}},
            {"tool": "Bash", "input": {"command": "git diff"}},
            {"tool": "Bash", "input": {"command": "haistack-sandbox -- npm test"}},
            {"tool": "Read", "input": {"file_path": "src/app.py"}},
            {"tool": "Grep", "input": {"pattern": "x", "path": "src"}},
            {"tool": "mcp__gitlab__get_issue", "input": {"issue_iid": 1}},
            {"tool": "TodoWrite", "input": {"todos": []}},
        ]
        for case in gated:
            with self.subTest(case=case):
                d = self._decide(case, tainted=True)
                self.assertEqual((d.decision, d.rule_id), ("ask", "HS-202"))
        for case in free:
            with self.subTest(case=case):
                self.assertEqual(self._decide(case, tainted=True).decision, "allow")

    def test_a_push_never_runs_code_of_the_project(self) -> None:
        """git push runs outside the OS sandbox with the user's key, so a Git hook must not come with it."""
        push = {"tool": "Bash", "input": {"command": "git push -u origin ai/1-x"}}
        config = os.path.join(self.box.project, ".git", "config")
        with open(config, encoding="utf-8") as f:
            good = f.read()
        self.assertEqual(self._decide(push).decision, "ask")
        for name, extra in (("hooks in the project", "[core]\n\thooksPath = .husky/_\n"),
                            ("settings from another file", "[include]\n\tpath = ../.gitconfig\n")):
            with self.subTest(name), open(config, "w", encoding="utf-8") as f:
                f.write(good + extra)
                f.flush()
                self.assertEqual(self._decide(push).decision, "deny")
        with open(config, "w", encoding="utf-8") as f:
            f.write(good)
        hook = os.path.join(self.box.project, ".git", "hooks", "pre-push")
        os.makedirs(os.path.dirname(hook))
        with open(hook, "w", encoding="utf-8") as f:
            f.write("npm test\n")
        self.assertEqual(self._decide(push).decision, "deny")

    def test_push_from_a_worktree(self) -> None:
        main = os.path.join(self.box.base, "main", ".git")
        os.makedirs(os.path.join(main, "worktrees", "w1"))
        os.replace(os.path.join(self.box.project, ".git", "config"), os.path.join(main, "config"))
        os.rmdir(os.path.join(self.box.project, ".git"))
        for path, text in ((os.path.join(self.box.project, ".git"), "gitdir: %s\n" % os.path.join(main, "worktrees", "w1")),
                           (os.path.join(main, "worktrees", "w1", "commondir"), "../..\n")):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        self.assertEqual(self._decide({"tool": "Bash", "input": {"command": "git push origin ai/1-x"}}).decision, "ask")
        self.assertEqual(self._decide({"tool": "Bash", "input": {"command": "git push other ai/1-x"}}).decision, "deny")

    def test_our_gitlab_templates_can_be_posted(self) -> None:
        """The guard must not block the text that the skills tell an agent to post."""
        folder = os.path.join(REPO, "templates", "repo", ".gitlab")
        paths = [os.path.join(folder, kind, name) for kind in ("issue_templates", "merge_request_templates")
                 for name in sorted(os.listdir(os.path.join(folder, kind)))]
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(os.path.basename(path)):
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                d = self._decide({"tool": "mcp__gitlab__create_issue", "input": {"title": "x", "description": text}})
                self.assertEqual((d.decision, d.rule_id), ("ask", "HS-302"), d.reason)

    def test_taint_never_relaxes_a_deny(self) -> None:
        d = self._decide({"tool": "Bash", "input": {"command": "cat .env"}}, tainted=True)
        self.assertEqual((d.decision, d.rule_id), ("deny", "HS-101"))


class RepoClassTest(unittest.TestCase):
    def _decide(self, repo_policy, tool, tool_input, engine="claude"):  # type: ignore[no-untyped-def]
        box = Sandbox(repo_policy)
        try:
            ctx = box.ctx(engine)
            return evaluate(ctx, normalize(engine, tool, tool_input, ctx.policy["meta_tools"]))
        finally:
            box.close()

    def test_restricted_repo_blocks_everything(self) -> None:
        d = self._decide({"classification": "restricted"}, "Read", {"file_path": "README.md"})
        self.assertEqual((d.decision, d.rule_id), ("deny", "HS-103"))

    def test_unknown_class_is_restricted(self) -> None:
        d = self._decide({"classification": "top-secret"}, "Read", {"file_path": "README.md"})
        self.assertEqual((d.decision, d.rule_id), ("deny", "HS-103"))

    def test_broken_repo_policy_is_restricted(self) -> None:
        box = Sandbox()
        try:
            with open(os.path.join(box.project, ".ai-policy.json"), "w", encoding="utf-8") as f:
                f.write("{not json")
            ctx = box.ctx()
            d = evaluate(ctx, normalize("claude", "Read", {"file_path": "README.md"}))
            self.assertEqual((d.decision, d.rule_id), ("deny", "HS-103"))
        finally:
            box.close()

    def test_confidential_repo_blocks_web(self) -> None:
        d = self._decide({"classification": "confidential"}, "WebFetch",
                         {"url": "https://docs.gitlab.com/x", "prompt": "x"})
        self.assertEqual((d.decision, d.rule_id), ("deny", "HS-103"))

    def test_engine_allowlist(self) -> None:
        d = self._decide({"classification": "internal", "engines_allowed": ["claude"]}, "fs_read",
                         {"path": "README.md"}, engine="kiro")
        self.assertEqual((d.decision, d.rule_id), ("deny", "HS-103"))

    def test_mcp_server_allowlist(self) -> None:
        d = self._decide({"classification": "internal", "mcp_servers": ["gitlab"]}, "mcp__code__query_graph",
                         {"query": "callers of login"})
        self.assertEqual((d.decision, d.rule_id), ("deny", "HS-103"))


class ProjectRootTest(unittest.TestCase):
    def test_project_inside_dot_claude_worktree_is_not_protected(self) -> None:
        box = Sandbox(project_name=os.path.join("repo", ".claude", "worktrees", "w1"))
        try:
            ctx = box.ctx()
            d = evaluate(ctx, normalize("claude", "Write", {"file_path": "src/app.py", "content": "x"}))
            self.assertEqual(d.decision, "allow", d.reason)
            d = evaluate(ctx, normalize("claude", "Write", {"file_path": ".claude/settings.json", "content": "{}"}))
            self.assertEqual(d.decision, "deny")
        finally:
            box.close()


if __name__ == "__main__":
    unittest.main()
