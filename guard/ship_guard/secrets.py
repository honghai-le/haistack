"""Find and redact secrets in text and in JSON-like objects."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List, Tuple

_NOT_PLACEHOLDER = r"(?![$<*{])"

_PATTERNS = [
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b"), "high"),
    ("aws-secret-access-key", re.compile(
        r"(?i)\baws[\w-]{0,20}(?:secret|sk)[\w-]{0,20}\s*[:=]\s*['\"]?[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+])"), "high"),
    ("gitlab-token", re.compile(r"\bgl(?:pat|ptt|dt|rt|soat|cbt|ffct|imt|agent|oas|wt)-[0-9A-Za-z_\-]{20,}"), "high"),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"), "high"),
    ("private-key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"), "high"),
    ("slack-token", re.compile(r"\bxox[abposr]-[0-9A-Za-z-]{10,}"), "high"),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"), "high"),
    ("openai-key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{32,}"), "high"),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}(?![0-9A-Za-z_\-])"), "high"),
    ("datadog-key", re.compile(
        r"(?i)\b(?:dd|datadog)[_-]?(?:api|app(?:lication)?)[_-]?key\s*[:=]\s*['\"]?[0-9a-f]{32,40}\b"), "high"),
    ("url-credentials", re.compile(
        r"(?i)\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@'\"]{1,64}:" + _NOT_PLACEHOLDER + r"[^\s@/'\"]{3,}@[^\s'\"]+"), "high"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "medium"),
    ("generic-secret-assignment", re.compile(
        r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)\b"
        r"\s*[:=]\s*['\"]" + _NOT_PLACEHOLDER + r"[^'\"\s]{8,}['\"]"), "medium"),
]


@dataclass(frozen=True)
class SecretFinding:
    kind: str
    confidence: str
    start: int
    end: int


def find_secrets(text: str) -> List[SecretFinding]:
    if not text:
        return []
    out: List[SecretFinding] = []
    for kind, rx, confidence in _PATTERNS:
        for m in rx.finditer(text):
            out.append(SecretFinding(kind, confidence, m.start(), m.end()))
    return out


def has_high(findings: List[SecretFinding]) -> bool:
    return any(f.confidence == "high" for f in findings)


def redact(text: str) -> Tuple[str, List[SecretFinding]]:
    findings = find_secrets(text)
    if not findings:
        return text, []
    spans = sorted((f.start, f.end, f.kind) for f in findings)
    merged: List[List[Any]] = []
    for start, end, kind in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end, kind])
    out = text
    for start, end, kind in reversed(merged):
        out = out[:start] + "[REDACTED:" + kind + "]" + out[end:]
    return out, findings


def redact_obj(obj: Any) -> Tuple[Any, List[SecretFinding]]:
    found: List[SecretFinding] = []

    def walk(o: Any) -> Any:
        if isinstance(o, str):
            r, f = redact(o)
            found.extend(f)
            return r
        if isinstance(o, list):
            return [walk(x) for x in o]
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        return o

    return walk(obj), found


def collect_strings(obj: Any, limit: int = 2000000) -> List[str]:
    out: List[str] = []
    total = 0

    def walk(o: Any) -> None:
        nonlocal total
        if total > limit:
            return
        if isinstance(o, str):
            out.append(o)
            total += len(o)
        elif isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)

    walk(obj)
    return out


# --------------------------------------------------------------------------- environment variables

_ENV_REF = re.compile(r"(?i)\$env:([A-Za-z_][A-Za-z0-9_]*)|\$\{?([A-Za-z_][A-Za-z0-9_]*)|%([A-Za-z_][A-Za-z0-9_]*)%")
_SECRET_WORDS = {"SECRET", "SECRETS", "TOKEN", "TOKENS", "PASSWORD", "PASSWD", "PASSPHRASE", "CREDENTIAL",
                 "CREDENTIALS", "APIKEY", "PRIVATEKEY", "PAT"}
_SECRET_PAIRS = {("API", "KEY"), ("ACCESS", "KEY"), ("PRIVATE", "KEY"), ("SECRET", "KEY"), ("CLIENT", "SECRET"),
                 ("SESSION", "TOKEN"), ("AUTH", "TOKEN"), ("SIGNING", "KEY"), ("ENCRYPTION", "KEY")}
# These hold a login inside an address, or a password under a short name.
_SECRET_NAMES = {"DATABASE_URL", "DB_URL", "PGPASSWORD", "MYSQL_PWD", "MONGODB_URI", "MONGO_URL", "REDIS_URL"}


def secret_env_name(name: str) -> bool:
    """True for names like GITLAB_TOKEN, AWS_SECRET_ACCESS_KEY or DB_PASSWORD. Not for PATH or TOKENIZERS_X."""
    if name.upper() in _SECRET_NAMES:
        return True
    parts = [p for p in name.upper().split("_") if p]
    if any(p in _SECRET_WORDS for p in parts):
        return True
    return any((a, b) in _SECRET_PAIRS for a, b in zip(parts, parts[1:]))


def secret_env_refs(text: str) -> List[str]:
    """Names of secret-looking environment variables that a command expands ($X, ${X}, $env:X, %X%)."""
    names = set()
    for m in _ENV_REF.finditer(text or ""):
        name = next(g for g in m.groups() if g)
        if secret_env_name(name):
            names.add(name)
    return sorted(names)
