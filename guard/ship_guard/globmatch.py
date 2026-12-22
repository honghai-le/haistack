"""Glob matching with ``**`` support for paths and names.

Matching is case-insensitive and uses ``/`` as the separator, so the same
patterns work on Linux, macOS and Windows.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import Iterable, List, Optional


@lru_cache(maxsize=2048)
def _compile(pattern: str) -> "re.Pattern[str]":
    out: List[str] = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "/" and pattern.endswith("/**") and i == n - 3:
            # "dir/**" also matches "dir" itself.
            out.append("(?:/.*)?")
            break
        if c == "*":
            if pattern.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern.startswith("**", i):
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$", re.IGNORECASE | re.DOTALL)


def glob_match(pattern: str, path: str) -> bool:
    return bool(_compile(pattern).match(path))


def to_posix(path: str) -> str:
    p = path.replace("\\", "/")
    p = re.sub(r"(?<!^)/{2,}", "/", p)
    if len(p) > 1 and p.endswith("/"):
        p = p[:-1]
    return p


def _is_abs(p: str) -> bool:
    return p.startswith("/") or bool(re.match(r"^[A-Za-z]:/", p))


def expand(pattern: str, home: str, tmp: str) -> str:
    if pattern.startswith("~/"):
        pattern = to_posix(home) + pattern[1:]
    return pattern.replace("{tmp}", to_posix(tmp))


def path_candidates(path: str, cwd: str, home: str, root: Optional[str] = None) -> List[str]:
    """Return [absolute] or [absolute, relative-to-root] for a path.

    The relative form exists only when the path is inside the project root.
    """
    p = str(path).strip().strip('"').strip("'")
    if not p:
        return []
    if p == "~" or p.startswith("~/") or p.startswith("~\\"):
        p = home + p[1:]
    if not os.path.isabs(p) and not re.match(r"^[A-Za-z]:[\\/]", p):
        p = os.path.join(cwd, p)
    absolute = to_posix(os.path.normpath(p))
    out = [absolute]
    base = to_posix(os.path.normpath(root or cwd))
    if absolute.lower().startswith(base.lower() + "/"):
        out.append(absolute[len(base) + 1:])
    return out


def is_inside(path_abs: str, root: str) -> bool:
    a = to_posix(path_abs).lower()
    r = to_posix(os.path.normpath(root)).lower()
    return a == r or a.startswith(r + "/")


def match_path(patterns: Iterable[str], candidates: List[str], home: str, tmp: str) -> bool:
    """True when any pattern matches the path.

    ``**/`` patterns match anywhere. Absolute and ``~/`` patterns match the
    absolute path. Other patterns are relative to the project root.
    """
    if not candidates:
        return False
    absolute = candidates[0]
    relative = candidates[1:]
    for raw in patterns:
        pat = expand(raw, home, tmp)
        if pat.startswith("**/"):
            # Inside the project, match the project-relative path only, so a
            # project that lives under a folder such as .claude/worktrees
            # is not caught by a "**/.claude/**" rule.
            targets = relative or [absolute]
        elif _is_abs(pat):
            targets = [absolute]
        else:
            targets = relative
        for t in targets:
            if glob_match(pat, t):
                return True
    return False
