import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "guard"))
import add_mcp  # noqa: E402
from haistack_guard.config import Context, load_policy  # noqa: E402
from haistack_guard.normalize import normalize  # noqa: E402
from haistack_guard.policy import evaluate  # noqa: E402

FILES = (add_mcp.POLICY, add_mcp.CLAUDE, add_mcp.KIRO, add_mcp.REPO)


class AddMcpTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.realpath(self._tmp.name)
        for path in FILES:
            os.makedirs(os.path.dirname(os.path.join(self.root, path)), exist_ok=True)
            shutil.copy(os.path.join(ROOT, path), os.path.join(self.root, path))
        patch = mock.patch.object(add_mcp, "ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)

    def run_tool(self, *argv: str):  # type: ignore[no-untyped-def]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = add_mcp.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def texts(self):  # type: ignore[no-untyped-def]
        out = {}
        for path in FILES:
            with open(os.path.join(self.root, path), encoding="utf-8") as f:
                out[path] = f.read()
        return out

    def decide(self, tool: str, **tool_input: str):  # type: ignore[no-untyped-def]
        path = os.path.join(self.root, add_mcp.POLICY)
        ctx = Context(policy=load_policy(path), policy_path=path, home=os.path.join(self.root, "home"), cwd=self.root,
                      project_root=self.root, engine="claude", session_id="t", tmp=os.path.join(self.root, "tmp"),
                      repo_policy={"classification": "internal"}, system_dir=os.path.join(self.root, "system"))
        d = evaluate(ctx, normalize("claude", tool, tool_input))
        return d.decision, d.rule_id

    def test_a_new_server_can_only_read(self) -> None:
        self.assertEqual(self.decide("mcp__logs__search_logs", query="x"), ("deny", "HS-301"))
        self.assertEqual(self.run_tool("logs", "https://mcp.example.com/logs")[0], 0)
        for tool in ("search_logs", "get-monitor", "listJobs", "describe_job", "find_host", "read_file"):
            with self.subTest(tool):
                self.assertEqual(self.decide("mcp__logs__" + tool, query="env:staging service:api")[0], "allow")
        for tool in ("create_monitor", "rerun_job", "mute_monitor", "get_or_create_user", "execute_sql", "something_new"):
            with self.subTest(tool):
                self.assertEqual(self.decide("mcp__logs__" + tool), ("deny", "HS-302"))
        self.assertEqual(self.decide("mcp__logs__query_table", sql="x"), ("ask", "HS-302"))

    def test_a_person_confirms_production(self) -> None:
        self.run_tool("logs", "https://mcp.example.com/logs")
        for value in ("env:production service:api", "service:api env:prod", 'environment="prd"', "production"):
            with self.subTest(value):
                self.assertEqual(self.decide("mcp__logs__search_logs", query=value), ("ask", "HS-303"))
        for value in ("env:product-test", "env:staging", "how does production work"):
            with self.subTest(value):
                self.assertEqual(self.decide("mcp__logs__search_logs", query=value)[0], "allow")

    def test_all_files_agree_and_the_proxy_starts_the_server(self) -> None:
        self.assertEqual(self.run_tool("jobs", "/opt/x/jobs-mcp", "--read-only")[0], 0)
        files = {p: json.loads(t) for p, t in self.texts().items()}
        names = list(files[add_mcp.POLICY]["mcp"]["servers"])
        self.assertIn("jobs", names)
        for path in (add_mcp.CLAUDE, add_mcp.KIRO):
            self.assertEqual(list(files[path]["mcpServers"]), names)
            entry = files[path]["mcpServers"]["jobs"]
            self.assertEqual(entry["command"], add_mcp.GUARD)
            self.assertEqual(entry["args"][entry["args"].index("--") + 1:], ["/opt/x/jobs-mcp", "--read-only"])
            self.assertEqual("--ask-as" in entry["args"], path == add_mcp.CLAUDE)
        self.assertEqual(files[add_mcp.REPO]["mcp_servers"], names)

    def test_a_remote_server_goes_through_the_installed_client(self) -> None:
        out = self.run_tool("logs", "https://mcp.example.com/logs")[1]
        self.assertIn("mcp-pin --server logs -- %s https://mcp.example.com/logs" % add_mcp.REMOTE, out)

    def test_add_then_remove_changes_nothing(self) -> None:
        before = self.texts()
        self.run_tool("jobs", "/opt/x/jobs-mcp")
        self.assertNotEqual(self.texts(), before)
        self.assertEqual(self.run_tool("--remove", "jobs")[0], 0)
        self.assertEqual(self.texts(), before)

    def test_bad_input_changes_no_file(self) -> None:
        before = self.texts()
        login = "https://user" + ":pw@mcp.example.com"
        for argv in (("logs", "http://mcp.example.com"), ("logs", login), ("logs", "https://x.example.com/?key=1"),
                     ("logs", "npx", "-y", "x"), ("Bad__name", "/opt/x"), ("gitlab", "/opt/x"),
                     ("--remove", "gitlab"), ("--remove", "nope")):
            with self.subTest(argv):
                code, _, err = self.run_tool(*argv)
                self.assertEqual(code, 1)
                self.assertTrue(err)
        for argv in ((), ("logs",), ("--help",), ("--remove",), ("--remove", "code", "knowledge")):
            with self.subTest(argv):
                self.assertEqual(self.run_tool(*argv)[0], 2)
        self.assertEqual(self.texts(), before)


if __name__ == "__main__":
    unittest.main()
