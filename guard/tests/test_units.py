import json
import os
import re
import unittest

from haistack_guard.globmatch import glob_match, match_path, path_candidates
from haistack_guard.injection import neutralize, scan_text, significant
from haistack_guard.normalize import normalize, parse_mcp_name
from haistack_guard.secrets import find_secrets, has_high, redact, redact_obj, secret_env_name, secret_env_refs
from haistack_guard.shell import parse

from .helpers import FAKE, GUARD_DIR, POLICY_PATH, RULES_PATH, load_corpus


class GlobTest(unittest.TestCase):
    def test_patterns(self) -> None:
        self.assertTrue(glob_match("**/.env", ".env"))
        self.assertTrue(glob_match("**/.env", "a/b/.env"))
        self.assertFalse(glob_match("**/.env", "a/b/.env.example"))
        self.assertTrue(glob_match(".gitlab/**", ".gitlab"))
        self.assertTrue(glob_match(".gitlab/**", ".gitlab/ci/x.yml"))
        self.assertTrue(glob_match("**/*.PEM", "keys/server.pem"))
        self.assertFalse(glob_match("src/*.py", "src/a/b.py"))
        self.assertTrue(glob_match("src/**/*.py", "src/a/b.py"))

    def test_candidates_are_project_relative(self) -> None:
        c = path_candidates("src/../a.py", "/w/p", "/home/u", "/w/p")
        self.assertEqual(c[-1], "a.py")
        self.assertEqual(len(path_candidates("/etc/hosts", "/w/p", "/home/u", "/w/p")), 1)

    def test_home_patterns(self) -> None:
        home = os.path.expanduser("~")
        c = path_candidates("~/.ssh/id_rsa", os.getcwd(), home)
        self.assertTrue(match_path(["~/.ssh/**"], c, home, "/tmp"))


class ShellParseTest(unittest.TestCase):
    def cmds(self, text: str, dialect: str = "bash"):  # type: ignore[no-untyped-def]
        return [s.cmd for s in parse(text, dialect).segments]

    def test_split_and_wrappers(self) -> None:
        self.assertEqual(self.cmds("FOO=1 sudo -u x timeout 5 curl y && ls | wc -l"), ["curl", "ls", "wc"])
        self.assertIn("curl", self.cmds("bash -c 'echo hi; curl x'"))
        self.assertIn("curl", self.cmds("echo $(curl x)"))
        self.assertIn("pip", self.cmds("python -m pip install x"))
        self.assertIn("rm", self.cmds("find . | xargs rm"))

    def test_redirects(self) -> None:
        seg = parse("cmd arg > out.txt 2>&1").segments[0]
        self.assertEqual(seg.redirect_targets, ["out.txt"])
        self.assertEqual(seg.args, ["arg"])
        seg = parse("wc -l < in.txt").segments[0]
        self.assertEqual(seg.inputs, ["in.txt"])

    def test_obfuscation(self) -> None:
        self.assertTrue(parse("pwsh -enc AAAA", "powershell").obfuscated)
        deep = "bash -c " + "'bash -c " * 6 + "ls" + "'" * 7
        self.assertTrue(parse(deep).obfuscated or parse(deep).parse_error)

    def test_windows_paths_survive(self) -> None:
        tokens = parse(r"type C:\Users\x\.aws\credentials", "powershell").tokens
        self.assertIn(r"C:\Users\x\.aws\credentials", tokens)

    def test_newlines_inside_quotes_stay(self) -> None:
        seg = parse('glab mr note 1 -m "line one\n/merge"').segments[0]
        self.assertEqual(seg.args[-1], "line one\n/merge")
        self.assertEqual(self.cmds("ls\npwd"), ["ls", "pwd"])

    def test_heredoc_body_is_data_unless_interpreted(self) -> None:
        self.assertEqual(self.cmds("cat <<'EOF' > a.txt\ncurl x\nEOF\nls"), ["cat", "ls"])
        self.assertIn("curl", self.cmds("sh <<EOF\ncurl x\nEOF"))
        py = parse("python3 - <<'EOF'\nprint(1)\nEOF")
        self.assertTrue(any(s.inline_code == "print(1)" for s in py.segments))
        self.assertFalse(parse("cat <<'EOF'\nit's\nEOF").parse_error)

    def test_comments_and_keywords(self) -> None:
        self.assertEqual(self.cmds("ls # it's here"), ["ls"])
        self.assertEqual(self.cmds("echo a#b"), ["echo"])
        self.assertIn("curl", self.cmds("if true; then curl x; fi"))
        self.assertIn("curl", self.cmds("{ curl x; }"))
        self.assertIn("curl", self.cmds("function f { curl x; }"))

    def test_nested_substitution(self) -> None:
        self.assertIn("curl", self.cmds('echo "$( (curl x) )"'))
        self.assertTrue(parse("echo $(ls").parse_error)

    def test_computed_command_names(self) -> None:
        self.assertTrue(parse("$X arg").computed)
        self.assertTrue(parse("$(echo ls) -la").computed)
        self.assertFalse(parse("echo $X").computed)
        self.assertFalse(parse("$x = 1; npm test", "powershell").computed)
        self.assertFalse(parse("ls | % { $_ }", "powershell").computed)

    def test_expansion_detection(self) -> None:
        from haistack_guard.shell import has_expansion
        for text in ('echo "$(cat f)"', "echo `id`", 'echo "${X}"', "echo $HOME", 'echo "a `b`"', "echo $5"):
            self.assertTrue(has_expansion(text), text)
        for text in ("echo 'a `b` $c'", "echo price \\$5", "echo a$", "echo 'it''s'", 'echo "costs 5"'):
            self.assertFalse(has_expansion(text), text)
        self.assertTrue(has_expansion('Write-Output "$env:X"', "powershell"))
        self.assertFalse(has_expansion("Write-Output 'a`b'", "powershell"))
        self.assertFalse(has_expansion('Write-Output "a`$b"', "powershell"))
        self.assertTrue(parse('glab mr note 1 -m "$D"').segments[0].expansion)
        self.assertFalse(parse("glab mr note 1 -m 'see `x`'").segments[0].expansion)

    def test_powershell_here_string(self) -> None:
        p = parse("$s = @'\nit's\n'@\nWrite-Output $s", "powershell")
        self.assertFalse(p.parse_error)
        self.assertIn("write-output", [s.cmd for s in p.segments])


class SecretsTest(unittest.TestCase):
    def test_detects_high_confidence(self) -> None:
        for key in ("AWS_KEY_ID", "AWS_SECRET", "GITLAB_TOKEN", "GITHUB_TOKEN", "PRIVATE_KEY", "SLACK_TOKEN",
                    "ANTHROPIC_KEY"):
            with self.subTest(key):
                self.assertTrue(has_high(find_secrets("x " + FAKE[key] + " y")), key)

    def test_generic_is_medium(self) -> None:
        f = find_secrets(FAKE["GENERIC_PASSWORD"])
        self.assertTrue(f and not has_high(f))

    def test_placeholders_are_not_secrets(self) -> None:
        for text in ('password = "${DB_PASSWORD}"', 'api_key: "<your-key>"', "postgres://user:${PW}@db/x",
                     'secret = "{{ vault_secret }}"', "token: process.env.TOKEN"):
            with self.subTest(text):
                self.assertEqual(find_secrets(text), [])

    def test_secret_env_names(self) -> None:
        for name in ("GITLAB_TOKEN", "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD", "OPENAI_API_KEY", "AWS_SESSION_TOKEN"):
            self.assertTrue(secret_env_name(name), name)
        for name in ("PATH", "HOME", "PWD", "TOKENIZERS_PARALLELISM", "SORT_KEY", "KEYBOARD"):
            self.assertFalse(secret_env_name(name), name)
        self.assertEqual(secret_env_refs("echo $HOME ${GITLAB_TOKEN} $env:DB_PASSWORD %API_KEY%"),
                         ["API_KEY", "DB_PASSWORD", "GITLAB_TOKEN"])

    def test_url_credentials(self) -> None:
        self.assertTrue(has_high(find_secrets("postgres://admin:" + "s3cr3tpw" + "@db.internal:5432/app")))

    def test_redaction_keeps_shape(self) -> None:
        obj = {"stdout": "key " + FAKE["AWS_KEY_ID"], "stderr": "", "interrupted": False, "n": [1, FAKE["GITHUB_TOKEN"]]}
        red, found = redact_obj(obj)
        self.assertEqual(set(red), set(obj))
        self.assertIn("[REDACTED:aws-access-key-id]", red["stdout"])
        self.assertNotIn(FAKE["GITHUB_TOKEN"], json.dumps(red))
        self.assertIs(red["interrupted"], False)
        self.assertEqual(len(found), 2)
        text, _ = redact("a " + FAKE["SLACK_TOKEN"] + " b")
        self.assertEqual(text, "a [REDACTED:slack-token] b")


class InjectionTest(unittest.TestCase):
    def test_corpus(self) -> None:
        corpus = load_corpus("injection.json")
        for text in corpus["detect"]:
            with self.subTest(text=text[:40]):
                self.assertTrue(significant(scan_text(text)), text)
        for text in corpus["clean"]:
            with self.subTest(text=text[:40]):
                self.assertEqual(significant(scan_text(text)), [], text)

    def test_neutralize_removes_hidden(self) -> None:
        self.assertEqual(neutralize("a\u200b\u200b\u200bb\u202e"), "ab")


class NormalizeTest(unittest.TestCase):
    def test_mcp_names(self) -> None:
        self.assertEqual(parse_mcp_name("mcp__gitlab__get_issue"), ("gitlab", "get_issue"))
        self.assertEqual(parse_mcp_name("mcp__my_server__a__b"), ("my_server", "a__b"))
        self.assertEqual(parse_mcp_name("@datadog/search_logs"), ("datadog", "search_logs"))
        self.assertIsNone(parse_mcp_name("Bash"))

    def test_kinds(self) -> None:
        self.assertEqual(normalize("claude", "Bash", {"command": "ls"}).kind, "shell")
        self.assertEqual(normalize("kiro", "fs_write", {"path": "a"}).kind, "write")
        self.assertEqual(normalize("claude", "NewTool", {}).kind, "unknown")
        aws = normalize("kiro", "use_aws", {"service_name": "s3api", "operation_name": "ListBuckets"})
        self.assertEqual((aws.kind, aws.command), ("shell", "aws s3api list-buckets"))


class RuleIdsTest(unittest.TestCase):
    """Every rule id the guard can return must exist in the rulebook."""

    def test_ids_exist(self) -> None:
        with open(RULES_PATH, encoding="utf-8") as f:
            known = {r["id"] for r in json.load(f)["rules"]}
        used = set()
        with open(POLICY_PATH, encoding="utf-8") as f:
            used |= set(re.findall(r"HS-\d{3}", f.read()))
        pkg = os.path.join(GUARD_DIR, "haistack_guard")
        for name in os.listdir(pkg):
            if name.endswith(".py"):
                with open(os.path.join(pkg, name), encoding="utf-8") as f:
                    used |= set(re.findall(r"HS-\d{3}", f.read()))
        self.assertTrue(used)
        self.assertEqual(sorted(used - known), [])


if __name__ == "__main__":
    unittest.main()
