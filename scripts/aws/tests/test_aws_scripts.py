"""Run the haistack AWS scripts against a fake AWS CLI.

Run: python3 -m unittest discover -s scripts/aws/tests
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
GUARD_SRC = os.path.join(os.path.dirname(os.path.dirname(SCRIPTS)), "guard")
BASH = shutil.which("bash")
POLICY = "arn:aws:iam::111111111111:policy/haistack-kill-switch"
OFF = {"Version": "2012-10-17", "Statement": [{"Sid": "KillSwitchOff", "Effect": "Deny", "Action": ["bedrock:InvokeModel"],
                                               "Resource": "arn:aws:bedrock:eu-west-1:111111111111:kill-switch-is-off"}]}
ON = {"Version": "2012-10-17", "Statement": [{"Sid": "KillSwitchOn", "Effect": "Deny", "Action": ["bedrock:Invoke*"], "Resource": "*"}]}


def posix(path):
    """Git Bash on Windows splits PATH on ':', so C:\\x becomes /c/x there."""
    path = os.path.abspath(path)
    if os.name == "nt" and len(path) > 1 and path[1] == ":":
        return "/" + path[0].lower() + path[2:].replace("\\", "/")
    return path


@unittest.skipUnless(BASH and shutil.which("python3"), "needs bash and python3")
class ScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "aws"), "w", newline="\n") as f:
            f.write('#!/usr/bin/env bash\nexec python3 "%s" "$@"\n' % posix(os.path.join(HERE, "fake_aws.py")))
        # The real guard from this repository, so ship-audit.sh checks real hash chains.
        with open(os.path.join(bin_dir, "haistack-guard"), "w", newline="\n") as f:
            f.write('#!/usr/bin/env bash\nPYTHONPATH="%s" exec python3 -m haistack_guard "$@"\n' % posix(GUARD_SRC))
        for name in ("aws", "haistack-guard"):
            os.chmod(os.path.join(bin_dir, name), 0o755)
        self.state_path = os.path.join(self.tmp, "state.json")
        self.save({
            "outputs": {"KillSwitchPolicyArn": POLICY, "AuditBucketName": "audit-bucket",
                        "BedrockLogGroupName": "/haistack/bedrock-invocations",
                        "BedrockLoggingRoleArn": "arn:aws:iam::111111111111:role/haistack-bedrock-logging"},
            "policy": {"default": "v1", "versions": [{"id": "v1", "doc": OFF, "created": "2026-12-01T00:00:00Z"}]},
        })
        # MSYS2_ARG_CONV_EXCL stops Git Bash on Windows from rewriting /haistack/... log group
        # names into Windows paths. Linux and macOS ignore it.
        self.env = dict(os.environ, FAKE_AWS_STATE=self.state_path, AWS_REGION="eu-west-1",
                        HAISTACK_GUARD=posix(os.path.join(bin_dir, "haistack-guard")), MSYS2_ARG_CONV_EXCL="/haistack")
        self.env["PATH"] = posix(bin_dir) + ":" + subprocess.run(
            [BASH, "-c", "printf %s \"$PATH\""], capture_output=True, text=True).stdout

    def save(self, state):
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(state, f)

    def state(self):
        with open(self.state_path, encoding="utf-8") as f:
            return json.load(f)

    def run_script(self, name, *args, stdin=""):
        return subprocess.run([BASH, posix(os.path.join(SCRIPTS, name)), *args], input=stdin,
                              capture_output=True, text=True, env=self.env, timeout=120)

    def default_sids(self):
        p = self.state()["policy"]
        doc = next(v for v in p["versions"] if v["id"] == p["default"])["doc"]
        return [s["Sid"] for s in doc["Statement"]]

    def records(self):
        return {k: json.loads(v["body"]) for k, v in self.state().get("objects", {}).items()}

    # kill-switch.sh

    def test_status_off(self):
        r = self.run_script("kill-switch.sh", "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Kill switch: OFF", r.stdout)

    def test_on_then_on_again(self):
        r = self.run_script("kill-switch.sh", "on", "--reason", "agent pushed secrets", "--incident", "INC-7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("turned on", r.stdout)
        self.assertEqual(self.default_sids(), ["KillSwitchOn"])
        (key, record), = self.records().items()
        self.assertTrue(key.startswith("audit-bucket/alerts/manual/"))
        self.assertEqual(record["reason"], "agent pushed secrets")
        self.assertEqual(record["result"], "turned on")
        self.assertIn("haistack-operator", record["by"])
        self.assertEqual(self.state()["objects"][key]["checksum"], "SHA256")
        r = self.run_script("kill-switch.sh", "on", "--reason", "again")
        self.assertIn("already on", r.stdout)
        self.assertEqual(len(self.state()["policy"]["versions"]), 2)
        self.assertIn("Kill switch: ON", self.run_script("kill-switch.sh", "status").stdout)

    def test_on_needs_reason(self):
        r = self.run_script("kill-switch.sh", "on")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.default_sids(), ["KillSwitchOff"])

    def test_off_needs_incident_and_exact_confirmation(self):
        self.run_script("kill-switch.sh", "on", "--reason", "x")
        r = self.run_script("kill-switch.sh", "off", "--reason", "reviewed")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--incident", r.stderr)
        r = self.run_script("kill-switch.sh", "off", "--reason", "reviewed", "--incident", "INC-7", stdin="yes\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not confirmed", r.stderr)
        self.assertEqual(self.default_sids(), ["KillSwitchOn"])
        self.assertEqual(len(self.records()), 1, "no record for an unconfirmed off")

    def test_off_writes_record_first_then_restores_off_version(self):
        self.run_script("kill-switch.sh", "on", "--reason", "x")
        r = self.run_script("kill-switch.sh", "off", "--reason", "reviewed", "--incident", "INC-7", stdin="turn off for INC-7\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["policy"]["default"], "v1")
        calls = self.state()["calls"]
        self.assertLess(max(i for i, c in enumerate(calls) if c == "s3api put-object"),
                        calls.index("iam set-default-policy-version"))
        offs = [r for r in self.records().values() if r["action"] == "off"]
        self.assertEqual(offs[0]["incident"], "INC-7")
        self.assertEqual(offs[0]["to_version"], "v1")

    def test_off_without_record_changes_nothing(self):
        self.run_script("kill-switch.sh", "on", "--reason", "x")
        s = self.state()
        s["fail_put"] = True
        self.save(s)
        r = self.run_script("kill-switch.sh", "off", "--reason", "reviewed", "--incident", "INC-7", stdin="turn off for INC-7\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.default_sids(), ["KillSwitchOn"])

    def test_on_with_full_version_list_keeps_an_off_version(self):
        s = self.state()
        s["policy"] = {"default": "v5", "versions": [
            {"id": "v1", "doc": OFF, "created": "2026-12-01T00:00:00Z"},
            {"id": "v2", "doc": ON, "created": "2026-12-02T00:00:00Z"},
            {"id": "v3", "doc": ON, "created": "2026-12-03T00:00:00Z"},
            {"id": "v4", "doc": ON, "created": "2026-12-04T00:00:00Z"},
            {"id": "v5", "doc": OFF, "created": "2026-12-05T00:00:00Z"}]}
        self.save(s)
        r = self.run_script("kill-switch.sh", "on", "--reason", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        ids = [v["id"] for v in self.state()["policy"]["versions"]]
        self.assertNotIn("v2", ids)
        self.assertIn("v1", ids)
        self.assertEqual(self.default_sids(), ["KillSwitchOn"])

    def test_off_creates_off_version_when_none_is_left(self):
        s = self.state()
        s["policy"] = {"default": "v2", "versions": [{"id": "v1", "doc": ON, "created": "2026-12-01T00:00:00Z"},
                                                     {"id": "v2", "doc": ON, "created": "2026-12-02T00:00:00Z"}]}
        self.save(s)
        r = self.run_script("kill-switch.sh", "off", "--reason", "r", "--incident", "INC-9", stdin="turn off for INC-9\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        p = self.state()["policy"]
        doc = next(v for v in p["versions"] if v["id"] == p["default"])["doc"]
        self.assertEqual(doc["Statement"][0]["Sid"], "KillSwitchOff")
        self.assertEqual(doc["Statement"][0]["Resource"], "arn:aws:bedrock:eu-west-1:111111111111:kill-switch-is-off")

    def test_status_warns_on_unknown_default(self):
        s = self.state()
        s["policy"]["versions"].append({"id": "v2", "doc": {"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": "*", "Resource": "*"}]}, "created": "2026-12-02T00:00:00Z"})
        s["policy"]["default"] = "v2"
        self.save(s)
        r = self.run_script("kill-switch.sh", "status")
        self.assertIn("UNKNOWN", r.stdout)
        self.assertIn("tampering", r.stdout)

    # enable-bedrock-logging.sh

    def test_logging_needs_explicit_text_choice(self):
        r = self.run_script("enable-bedrock-logging.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("bedrock_logging", self.state())

    def test_logging_metadata_only(self):
        r = self.run_script("enable-bedrock-logging.sh", "--text", "no")
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = self.state()["bedrock_logging"]
        self.assertEqual(cfg["cloudWatchConfig"]["logGroupName"], "/haistack/bedrock-invocations")
        self.assertFalse(cfg["textDataDeliveryEnabled"])

    def test_logging_does_not_replace_other_setting(self):
        s = self.state()
        s["bedrock_logging"] = {"cloudWatchConfig": {"logGroupName": "/other"}, "textDataDeliveryEnabled": True}
        self.save(s)
        r = self.run_script("enable-bedrock-logging.sh", "--text", "yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.state()["bedrock_logging"]["cloudWatchConfig"]["logGroupName"], "/other")
        r = self.run_script("enable-bedrock-logging.sh", "--text", "yes", "--replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.state()["bedrock_logging"]["textDataDeliveryEnabled"])

    # ship-audit.sh

    def chain(self, count):
        """Text of a real guard audit file with COUNT chained records."""
        sys.path.insert(0, GUARD_SRC)
        from haistack_guard.audit import AuditLog
        home = tempfile.mkdtemp(dir=self.tmp)
        log = AuditLog(home)
        for i in range(count):
            log.write("tool_decision", decision="allow", tool="Read", rule_id="HS-401", n=i)
        with open(log.path_for(), encoding="utf-8") as f:
            return f.read()

    def audit_home(self, files):
        home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(home, "audit"), exist_ok=True)
        for name, text in files.items():
            with open(os.path.join(home, "audit", name), "w", newline="\n") as f:
                f.write(text)
        return home

    def test_ship_skips_today_and_does_not_ship_twice(self):
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        home = self.audit_home({"2026-12-20.jsonl": self.chain(2), today + ".jsonl": self.chain(1)})
        r = self.run_script("ship-audit.sh", "--bucket", "audit-bucket", "--home", posix(home))
        self.assertEqual(r.returncode, 0, r.stderr)
        keys = list(self.state()["objects"])
        self.assertEqual(len(keys), 1)
        self.assertRegex(keys[0], r"^audit-bucket/guard/AROAEXAMPLE:alice/[^/]+/2026-12-20\.jsonl$")
        r = self.run_script("ship-audit.sh", "--bucket", "audit-bucket", "--home", posix(home))
        self.assertIn("0 file(s) shipped", r.stdout)
        r = self.run_script("ship-audit.sh", "--bucket", "audit-bucket", "--home", posix(home), "--include-today")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 file(s) shipped", r.stdout)

    def test_ship_broken_chain_is_shipped_and_fails(self):
        lines = self.chain(3).splitlines(True)
        home = self.audit_home({"2026-12-20.jsonl": lines[0] + lines[2]})  # a record was removed
        r = self.run_script("ship-audit.sh", "--bucket", "audit-bucket", "--home", posix(home))
        self.assertEqual(r.returncode, 2)
        self.assertIn("broken", r.stderr)
        self.assertEqual(len(self.state()["objects"]), 1)

    def test_ship_changed_file_is_shipped_again_with_warning(self):
        home = self.audit_home({"2026-12-20.jsonl": self.chain(1)})
        r = self.run_script("ship-audit.sh", "--bucket", "audit-bucket", "--home", posix(home))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.audit_home({"2026-12-20.jsonl": self.chain(2)})
        r = self.run_script("ship-audit.sh", "--bucket", "audit-bucket", "--home", posix(home))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("changed after it was shipped", r.stderr)
        self.assertIn("1 file(s) shipped", r.stdout)


if __name__ == "__main__":
    unittest.main()
