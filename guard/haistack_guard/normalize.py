"""Turn Claude Code and Kiro tool calls into one shape for the policy."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Kiro tool names differ between IDE and CLI versions. Unknown names fall
# back to the "unknown" kind, which the policy asks a human about.
KIND_BY_NAME = {
    # Claude Code
    "bash": "shell", "powershell": "shell", "read": "read", "notebookread": "read",
    "write": "write", "edit": "edit", "multiedit": "edit", "notebookedit": "edit",
    "glob": "search", "grep": "search", "ls": "search",
    "webfetch": "web_fetch", "websearch": "web_search",
    # Kiro and other agents (best effort)
    "execute_bash": "shell", "executebash": "shell", "shell": "shell", "execute_pwsh": "shell",
    "executepwsh": "shell", "run_command": "shell", "runcommand": "shell",
    "fs_read": "read", "read_file": "read", "readfile": "read", "readcode": "read",
    "read_multiple_files": "read", "readmultiplefiles": "read",
    "fs_write": "write", "write_file": "write", "fswrite": "write", "fs_append": "write", "fsappend": "write",
    "create_file": "write", "createfile": "write",
    "str_replace": "edit", "strreplace": "edit", "edit_file": "edit", "editfile": "edit",
    "delete_file": "delete", "deletefile": "delete",
    "grep_search": "search", "grepsearch": "search", "file_search": "search", "filesearch": "search",
    "list_directory": "search", "listdirectory": "search", "glob_search": "search",
    "web_fetch": "web_fetch", "fetch": "web_fetch", "web_search": "web_search",
    "use_aws": "aws_api", "useaws": "aws_api",
}

PATH_KEYS = ("file_path", "path", "notebook_path", "filePath", "target_file", "targetFile", "directory",
             "dir", "file", "filename")
PATH_LIST_KEYS = ("paths", "files", "filePaths", "file_paths")
CONTENT_KEYS = ("content", "new_string", "new_source", "text", "file_text", "newStr", "new_str", "contents")


@dataclass
class Call:
    engine: str
    raw_name: str
    kind: str
    tool_input: Dict[str, Any] = field(default_factory=dict)
    mcp_server: str = ""
    mcp_tool: str = ""
    paths: List[str] = field(default_factory=list)
    patterns: List[str] = field(default_factory=list)
    command: str = ""
    dialect: str = "bash"
    url: str = ""
    content: str = ""


def parse_mcp_name(name: str) -> Optional[Tuple[str, str]]:
    if name.startswith("mcp__"):
        rest = name[5:]
        if "__" in rest:
            server, tool = rest.split("__", 1)
            return server, tool
    m = re.match(r"^@([^/]+)/(.+)$", name)
    if m:
        return m.group(1), m.group(2)
    return None


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            if isinstance(v, str):
                yield v
            elif isinstance(v, dict):
                for k in ("path", "file_path", "filePath"):
                    if isinstance(v.get(k), str):
                        yield v[k]


def normalize(engine: str, name: str, tool_input: Any, meta_tools: Iterable[str] = ()) -> Call:
    name = name or ""
    ti: Dict[str, Any] = tool_input if isinstance(tool_input, dict) else {"value": tool_input}
    mcp = parse_mcp_name(name)
    if mcp:
        kind = "mcp"
    elif name in set(meta_tools):
        kind = "meta"
    else:
        kind = KIND_BY_NAME.get(name.lower(), "unknown")

    call = Call(engine=engine, raw_name=name, kind=kind, tool_input=ti)
    if mcp:
        call.mcp_server, call.mcp_tool = mcp

    for key in PATH_KEYS:
        if isinstance(ti.get(key), str) and ti[key]:
            call.paths.append(ti[key])
    for key in PATH_LIST_KEYS:
        call.paths.extend(p for p in _strings(ti.get(key)) if p)

    if name.lower() == "glob" and isinstance(ti.get("pattern"), str):
        call.patterns.append(ti["pattern"])
    for key in ("glob", "include", "includePattern", "include_pattern"):
        if isinstance(ti.get(key), str):
            call.patterns.append(ti[key])

    for key in ("command", "cmd", "script"):
        if isinstance(ti.get(key), str):
            call.command = ti[key]
            break
    call.dialect = "powershell" if name.lower() in ("powershell", "execute_pwsh", "executepwsh") else "bash"

    if isinstance(ti.get("url"), str):
        call.url = ti["url"]

    parts = [ti[k] for k in CONTENT_KEYS if isinstance(ti.get(k), str)]
    edits = ti.get("edits")
    if isinstance(edits, list):
        for e in edits:
            if isinstance(e, dict) and isinstance(e.get("new_string"), str):
                parts.append(e["new_string"])
    call.content = "\n".join(parts)

    if kind == "aws_api":
        service = str(ti.get("service_name") or ti.get("service") or "")
        operation = str(ti.get("operation_name") or ti.get("operation") or "")
        operation = re.sub(r"(?<!^)(?=[A-Z])", "-", operation).lower().replace("_", "-")
        profile = ti.get("profile_name") or ti.get("profile")
        call.command = "aws %s %s" % (service.lower(), operation)
        if profile:
            call.command += " --profile %s" % profile
        call.kind = "shell"
    return call
