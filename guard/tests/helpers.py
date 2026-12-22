"""Shared test helpers.

Fake secrets are built at run time from pieces, so this repository never
holds a string that looks like a real credential (push protection and
secret scanners stay quiet, and nobody copies a "real-looking" key).
"""
from __future__ import annotations

import json
import os
import tempfile
from typing import Any, Dict, Optional

from haistack_guard.config import Context, load_policy, load_repo_policy

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD_DIR = os.path.dirname(HERE)
REPO = os.path.dirname(GUARD_DIR)
POLICY_PATH = os.path.join(REPO, "harness", "policy", "guard-policy.json")
RULES_PATH = os.path.join(REPO, "rulebook", "rules.json")
CORPUS = os.path.join(HERE, "corpus")

FAKE = {
    "AWS_KEY_ID": "AKIA" + "HAISTACKTEST" + "0000",
    "AWS_SECRET": "aws_secret_access_key = " + ("Ab1/" * 10),
    "GITLAB_TOKEN": "glp" + "at-" + "haistackTEST" + "x" * 12,
    "GITHUB_TOKEN": "gh" + "p_" + "A" * 36,
    "PRIVATE_KEY": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "SLACK_TOKEN": "xo" + "xb-" + "1" * 12,
    "ANTHROPIC_KEY": "sk-" + "ant-" + "t" * 24,
    "GENERIC_PASSWORD": 'password = "' + "hunter" + "2hunter2" + '"',
    "URL_LOGIN": "user" + ":" + "pass" + "@",
}


def fill(value: Any, extra: Optional[Dict[str, str]] = None) -> Any:
    table = dict(FAKE, **(extra or {}))
    if isinstance(value, str):
        for key, secret in table.items():
            value = value.replace("{" + key + "}", secret)
        return value
    if isinstance(value, list):
        return [fill(v, extra) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, extra) for k, v in value.items()}
    return value


def load_corpus(name: str) -> Any:
    with open(os.path.join(CORPUS, name), "r", encoding="utf-8") as f:
        return json.load(f)


class Sandbox:
    """A temporary project folder and guard home for one test."""

    def __init__(self, repo_policy: Optional[Dict[str, Any]] = None, project_name: str = "project") -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = os.path.realpath(self._tmp.name)
        self.base = base
        self.project = os.path.join(base, project_name)
        self.home = os.path.join(base, "guard-home")
        os.makedirs(os.path.join(self.project, ".git"))
        with open(os.path.join(self.project, ".git", "config"), "w", encoding="utf-8") as f:
            f.write('[remote "origin"]\n\turl = https://gitlab.example.com/shop/app.git\n')
        os.makedirs(self.home)
        if repo_policy is not None:
            with open(os.path.join(self.project, ".ai-policy.json"), "w", encoding="utf-8") as f:
                json.dump(repo_policy, f)

    def ctx(self, engine: str = "claude", session_id: str = "test-session", tmp: Optional[str] = None) -> Context:
        policy = load_policy(POLICY_PATH)
        return Context(policy=policy, policy_path=POLICY_PATH, home=self.home, cwd=self.project,
                       project_root=self.project, engine=engine, session_id=session_id,
                       tmp=tmp or os.path.join(self.base, "tmp"),
                       repo_policy=load_repo_policy(self.project, policy.get("default_classification", "internal")),
                       system_dir=os.path.join(self.base, "system"))

    def close(self) -> None:
        self._tmp.cleanup()
