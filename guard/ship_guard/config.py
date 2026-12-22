"""Find and load the guard policy, the guard home and the repository policy."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

POLICY_FILE = "guard-policy.json"
REPO_POLICY_FILE = ".ai-policy.json"
CLASSIFICATIONS = ("public", "internal", "confidential", "restricted")


class PolicyError(Exception):
    """The policy is missing or broken. Callers must fail closed."""


def system_dir() -> str:
    if sys.platform.startswith("win"):
        return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "slop2ship")
    if sys.platform == "darwin":
        return "/Library/Application Support/slop2ship"
    return "/etc/slop2ship"


def resolve_policy_path(explicit: Optional[str] = None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("SLOP2SHIP_POLICY")
    if env:
        return env
    return os.path.join(system_dir(), POLICY_FILE)


def load_policy(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise PolicyError("policy file not found: %s" % path)
    except (OSError, ValueError) as exc:
        raise PolicyError("policy file unreadable: %s (%s)" % (path, exc))
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise PolicyError("policy file has an unknown schema: %s" % path)
    for key in ("paths", "shell", "git", "aws", "web", "mcp"):
        if not isinstance(data.get(key), dict):
            raise PolicyError("policy file is missing section %r" % key)
    return data


def resolve_home(explicit: Optional[str] = None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("SLOP2SHIP_HOME")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".slop2ship")


def find_project_root(cwd: str) -> str:
    current = os.path.abspath(cwd or os.getcwd())
    probe = current
    while True:
        if os.path.exists(os.path.join(probe, REPO_POLICY_FILE)) or os.path.exists(os.path.join(probe, ".git")):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            return current
        probe = parent


def load_repo_policy(project_root: str, default_classification: str) -> Dict[str, Any]:
    path = os.path.join(project_root, REPO_POLICY_FILE)
    base: Dict[str, Any] = {"classification": default_classification, "present": False}
    if not os.path.exists(path):
        return base
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        # A broken repository policy is treated as restricted: fail closed.
        return {"classification": "restricted", "present": True, "error": "unreadable .ai-policy.json"}
    if not isinstance(data, dict):
        return {"classification": "restricted", "present": True, "error": "invalid .ai-policy.json"}
    cls = str(data.get("classification", default_classification)).lower()
    if cls not in CLASSIFICATIONS:
        cls = "restricted"
    data["classification"] = cls
    data["present"] = True
    return data


@dataclass
class Context:
    policy: Dict[str, Any]
    policy_path: str
    home: str
    cwd: str
    project_root: str
    engine: str = "claude"
    session_id: str = ""
    user_home: str = field(default_factory=lambda: os.path.expanduser("~"))
    tmp: str = field(default_factory=tempfile.gettempdir)
    repo_policy: Dict[str, Any] = field(default_factory=dict)
    system_dir: str = field(default_factory=system_dir)


def build_context(policy_path: Optional[str], home: Optional[str], cwd: str, engine: str,
                  session_id: str, project_root: Optional[str] = None) -> Context:
    path = resolve_policy_path(policy_path)
    policy = load_policy(path)
    root = project_root or find_project_root(cwd)
    repo = load_repo_policy(root, policy.get("default_classification", "internal"))
    return Context(policy=policy, policy_path=path, home=resolve_home(home), cwd=os.path.abspath(cwd or "."),
                   project_root=root, engine=engine, session_id=session_id, repo_policy=repo)


def kill_switch_reason(ctx: Context) -> str:
    env = os.environ.get("SLOP2SHIP_KILL_SWITCH", "").strip().lower()
    if env in ("1", "true", "on", "yes"):
        return "the SLOP2SHIP_KILL_SWITCH environment variable is on"
    for folder in (ctx.system_dir, ctx.home):
        marker = os.path.join(folder, "KILL")
        if os.path.exists(marker):
            return "the kill switch file %s exists" % marker
    return ""
