"""Run the hooks as real processes, the way Claude Code and Kiro call them."""
import json
import os
import subprocess
import sys
import unittest

from .helpers import FAKE, GUARD_DIR, POLICY_PATH, Sandbox


class HookProcessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.box = Sandbox()

    def tearDown(self) -> None:
        self.box.close()

    def run_hook(self, engine, event, payload, policy=POLICY_PATH):  # type: ignore[no-untyped-def]
        env = dict(os.environ, PYTHONPATH=GUARD_DIR)
        env.pop("HAISTACK_KILL_SWITCH", None)
        cmd = [sys.executable, "-m", "haistack_guard", "hook", engine, event, "--policy", policy,
               "--home", self.box.home]
        data = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run(cmd, input=data.encode(), capture_output=True, timeout=60, env=env)

    def claude(self, event, **fields):  # type: ignore[no-untyped-def]
        payload = {"session_id": "hook-test", "cwd": self.box.project, "hook_event_name": event}
        payload.update(fields)
        return payload

    def test_claude_allow_prints_nothing(self) -> None:
        p = self.run_hook("claude", "pre", self.claude("PreToolUse", tool_name="Bash", tool_input={"command": "ls"}))
        self.assertEqual((p.returncode, p.stdout.strip()), (0, b""))

    def test_claude_deny(self) -> None:
        p = self.run_hook("claude", "pre", self.claude("PreToolUse", tool_name="Bash",
                                                       tool_input={"command": "cat .env"}))
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("HS-101", out["permissionDecisionReason"])

    def test_claude_ask(self) -> None:
        p = self.run_hook("claude", "pre", self.claude("PreToolUse", tool_name="Bash",
                                                       tool_input={"command": "git push origin ai/1-x"}))
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_fails_closed_without_policy(self) -> None:
        p = self.run_hook("claude", "pre", self.claude("PreToolUse", tool_name="Read", tool_input={"file_path": "a"}),
                          policy=os.path.join(self.box.base, "missing.json"))
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("HS-501", out["permissionDecisionReason"])

    def test_fails_closed_on_bad_input(self) -> None:
        p = self.run_hook("claude", "pre", "{not json")
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_claude_post_redacts(self) -> None:
        response = {"stdout": "key=" + FAKE["AWS_KEY_ID"], "stderr": "", "interrupted": False, "isImage": False}
        p = self.run_hook("claude", "post", self.claude("PostToolUse", tool_name="Bash",
                                                        tool_input={"command": "cat x"}, tool_response=response))
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertNotIn(FAKE["AWS_KEY_ID"], json.dumps(out))
        self.assertEqual(set(out["updatedToolOutput"]), set(response))
        self.assertIn("HS-101", out["additionalContext"])

    def test_claude_prompt_with_secret_is_blocked(self) -> None:
        p = self.run_hook("claude", "prompt", self.claude("UserPromptSubmit",
                                                          prompt="deploy with " + FAKE["GITHUB_TOKEN"]))
        out = json.loads(p.stdout)
        self.assertEqual(out["decision"], "block")
        self.assertNotIn(FAKE["GITHUB_TOKEN"], p.stdout.decode())

    def test_claude_session_start_context(self) -> None:
        p = self.run_hook("claude", "session-start", self.claude("SessionStart", source="startup"))
        self.assertIn("haistack guard is active", json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_kiro_blocks_with_exit_2(self) -> None:
        payload = {"tool_name": "execute_bash", "tool_input": {"command": "cat .env"}, "cwd": self.box.project}
        p = self.run_hook("kiro", "pre", payload)
        self.assertEqual(p.returncode, 2)
        self.assertIn(b"HS-101", p.stderr)

    def test_kiro_ask_also_blocks(self) -> None:
        payload = {"toolName": "execute_bash", "toolInput": {"command": "git push origin ai/1-x"},
                   "workspace": self.box.project}
        self.assertEqual(self.run_hook("kiro", "pre", payload).returncode, 2)

    def test_kiro_allow(self) -> None:
        payload = {"tool": {"name": "fs_read", "input": {"path": "README.md"}}, "cwd": self.box.project}
        self.assertEqual(self.run_hook("kiro", "pre", payload).returncode, 0)

    def test_kiro_unknown_payload_fails_closed(self) -> None:
        p = self.run_hook("kiro", "pre", {"something": "else"})
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
