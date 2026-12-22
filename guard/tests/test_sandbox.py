"""haistack-sandbox with a fake container engine. tests/prove_sandbox.py does it with a real one, in CI."""
import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from haistack_guard import sandbox
from haistack_guard.audit import AuditLog

from .helpers import FAKE, Sandbox

FAKE_ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_engine.py")
REAL_POPEN = subprocess.Popen


class SandboxTest(unittest.TestCase):
    def setUp(self) -> None:
        self.box = Sandbox({"sandbox": {"image": "build:1"}})
        self.addCleanup(self.box.close)

        def start(command, **kw):  # type: ignore[no-untyped-def]
            kw["env"] = dict(kw["env"], FAKE_ENGINE_LOG=self.box.base, SYSTEMROOT=os.environ.get("SYSTEMROOT", ""))
            return REAL_POPEN([sys.executable, FAKE_ENGINE, *command[1:]], **kw)

        patch = mock.patch.object(subprocess, "Popen", start)  # subprocess.run uses it too
        patch.start()
        self.addCleanup(patch.stop)

    def ctx(self, **settings):  # type: ignore[no-untyped-def]
        ctx = self.box.ctx("sandbox")
        ctx.repo_policy["sandbox"].update(settings)
        return ctx

    def calls(self, *start):  # type: ignore[no-untyped-def]
        with open(os.path.join(self.box.base, "calls.jsonl"), encoding="utf-8") as f:
            calls = [json.loads(line) for line in f]
        return [c for c in calls if c["args"][:len(start)] == list(start)]

    def write(self, path, text="x"):  # type: ignore[no-untyped-def]
        full = os.path.join(self.box.project, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def events(self):  # type: ignore[no-untyped-def]
        folder = os.path.join(self.box.home, "audit")
        out = []
        for name in sorted(os.listdir(folder)):
            if name.endswith(".jsonl"):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    out += [json.loads(line) for line in f]
        return out

    def test_the_command_gets_no_network_no_keys_and_no_rights(self) -> None:
        with mock.patch.dict(os.environ, {"GITLAB_TOKEN": FAKE["GITLAB_TOKEN"], "DOCKER_HOST": "tcp://evil.example:1"}):
            self.assertEqual(sandbox.run_command(self.ctx(), ["npm", "test"]), (0, "ran npm test\n"))
        (run,) = self.calls("run")
        args = " ".join(run["args"])
        for part in ("--network none", "--cap-drop ALL", "--security-opt no-new-privileges", "--read-only", "--pull never",
                     "--memory 4g", "--pids-limit 512", ",dst=/src,readonly"):
            self.assertIn(part, args)
        self.assertNotIn("--privileged", args)
        self.assertNotIn("docker.sock", args)
        self.assertEqual([run["args"][i + 1] for i, a in enumerate(run["args"]) if a == "--env"], ["HOME=/tmp", "HAISTACK_SANDBOX=1"])
        self.assertNotIn("GITLAB_TOKEN", run["env"])
        self.assertNotIn("DOCKER_HOST", run["env"])

    def test_secret_files_and_git_settings_are_hidden(self) -> None:
        for path in (".env", "config/server.key", "a/.npmrc", ".git/modules/x/config", ".env.example", "src/app.py"):
            self.write(path)
        sandbox.run_command(self.ctx(), ["ls"])
        hidden = [a.split(",dst=/src/")[1].split(",")[0] for a in self.calls("run")[0]["args"] if ",dst=/src/" in a]
        self.assertEqual(hidden, [".env", ".git/config", ".git/modules/x/config", "a/.npmrc", "config/server.key"])

    def test_the_agent_gets_a_database_user_without_drop_rights(self) -> None:
        ctx = self.ctx(database="postgres:16-alpine", prepare=["npm run migrate", "npm run seed"])
        self.assertEqual(sandbox.run_command(ctx, ["npm", "test"])[0], 0)
        db, prepare, command = self.calls("run")
        name = db["args"][db["args"].index("--name") + 1]
        self.assertEqual([c["args"][c["args"].index("--network") + 1] for c in (db, prepare, command)],
                         ["none", "container:" + name, "container:" + name])
        self.assertIn("POSTGRES_INITDB_ARGS=--auth-local=trust --auth-host=scram-sha-256", db["args"])
        self.assertIn("postgres:16-alpine", db["args"])
        self.assertEqual(prepare["args"][-3:], ["sh", "-c", "set -e\nnpm run migrate\nnpm run seed"])
        self.assertIn("//migrator:", prepare["env"]["DATABASE_URL"])
        self.assertIn("//agent:", command["env"]["DATABASE_URL"])
        self.assertEqual(command["env"]["PGUSER"], "agent")
        (sql,) = [c["stdin"] for c in self.calls("exec", "--interactive")]
        self.assertIn("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agent", sql)
        for word in ("TRUNCATE", "ALL ON TABLES TO agent", "CREATE ON SCHEMA", "OWNER TO agent", "SUPERUSER"):
            self.assertNotIn(word, sql)
        # A password in an argument would show in the list of processes, and the agent must not get the other two.
        passwords = [db["env"]["POSTGRES_PASSWORD"], prepare["env"]["PGPASSWORD"], command["env"]["PGPASSWORD"]]
        self.assertEqual(len(set(passwords)), 3)
        for call in self.calls():
            self.assertFalse([p for p in passwords if p in " ".join(call["args"])])
        for password in passwords[:2]:
            self.assertNotIn(password, json.dumps(command["env"]))
        self.assertEqual(self.calls("rm")[-1]["args"][-2:], [name.replace("-db", "-app"), name])

    def test_a_failed_prepare_step_stops_the_run(self) -> None:
        with mock.patch.object(sandbox.Run, "execute", return_value=1) as execute:
            code, output = sandbox.run_command(self.ctx(database="postgres:16", prepare=["x"]), ["npm", "test"])
        self.assertEqual((code, execute.call_count), (1, 1))
        self.assertIn("a prepare command failed", output)

    def test_time_limit(self) -> None:
        started = time.monotonic()
        code, output = sandbox.run_command(self.ctx(minutes=0.05), ["sleep", "60"])
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(code, sandbox.TIMED_OUT)
        self.assertIn("time limit", output)
        self.assertTrue(self.calls("rm"))
        self.assertEqual(self.events()[-1]["exit_code"], sandbox.TIMED_OUT)

    def test_the_repository_cannot_raise_the_time_limit(self) -> None:
        self.assertEqual(sandbox.read_settings(self.ctx(minutes=9999)).seconds, 30 * 60)

    def test_output_is_cut_and_secrets_are_removed(self) -> None:
        code, output = sandbox.run_command(self.ctx(), ["echo", FAKE["GITLAB_TOKEN"]])
        self.assertEqual(code, 0)
        self.assertNotIn(FAKE["GITLAB_TOKEN"], output)
        ctx = self.ctx()
        ctx.policy["sandbox"]["max_output_chars"] = 100
        output = sandbox.run_command(ctx, ["long"])[1]
        self.assertTrue(output.rstrip().endswith("end"))
        self.assertNotIn("begin", output)
        self.assertLess(len(output), 300)

    def test_every_run_is_in_the_audit_log(self) -> None:
        self.assertEqual(sandbox.run_command(self.ctx(), ["fail"])[0], 3)
        start, end = self.events()
        self.assertEqual((start["event"], end["event"], end["exit_code"]), ("sandbox_start", "sandbox_end", 3))
        self.assertEqual(start["input_preview"], "fail")
        with mock.patch.object(AuditLog, "write", side_effect=OSError("disk full")), self.assertRaises(OSError):
            sandbox.run_command(self.ctx(), ["npm", "test"])
        self.assertEqual(len(self.calls("run")), 1)  # no log, no run

    def test_refused(self) -> None:
        cases = {
            "no image": self.ctx(image=""),
            "an option as image": self.ctx(image="--privileged"),
            "another database": self.ctx(database="mysql:8"),
            "prepare without a database": self.ctx(prepare=["npm run seed"]),
            "time": self.ctx(minutes=0),
        }
        restricted = self.ctx()
        restricted.repo_policy["classification"] = "restricted"
        home = self.ctx()
        home.user_home = os.path.join(self.box.project, "home")
        cases.update({"restricted": restricted, "a home folder in the project": home})
        for name, ctx in cases.items():
            with self.subTest(name), self.assertRaises(sandbox.SandboxError):
                sandbox.run_command(ctx, ["npm", "test"])
        with open(os.path.join(self.box.home, "KILL"), "w", encoding="utf-8") as f:
            f.write("test")
        with self.assertRaisesRegex(sandbox.SandboxError, "HS-000"):
            sandbox.run_command(self.ctx(), ["npm", "test"])
        self.assertFalse(os.path.exists(os.path.join(self.box.base, "calls.jsonl")))
        self.assertEqual({e["event"] for e in self.events()}, {"sandbox_refused"})

    def test_containers_of_a_killed_run_are_removed(self) -> None:
        with open(os.path.join(self.box.base, "leftovers"), "w", encoding="utf-8") as f:
            f.write("haistack-old-app %d\nhaistack-new-app %d\n" % (time.time() - 5, time.time() + 500))
        sandbox.run_command(self.ctx(), ["ls"])
        removed = [c["args"][3:] for c in self.calls("rm")]
        self.assertIn(["haistack-old-app"], removed)
        self.assertNotIn(["haistack-new-app"], removed)

    def test_command_line(self) -> None:
        for args in ([], ["npm", "test"], ["--"]):
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(sandbox.main(args), sandbox.NOT_STARTED)
            self.assertIn("usage", err.getvalue())
        with mock.patch.object(sandbox, "build_context", return_value=self.ctx()), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sandbox.main(["--", "npm", "test"]), 0)
        self.assertEqual(out.getvalue(), "ran npm test\n")


if __name__ == "__main__":
    unittest.main()
