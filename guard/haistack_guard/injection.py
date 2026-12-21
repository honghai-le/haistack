"""Heuristic prompt-injection signals in untrusted text.

Detection is never complete. A miss must not be dangerous, which is why the
guard also limits what an agent can do (no egress, no secrets, no merges).
A hit taints the session so a human confirms every non-read-only action.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List

from .secrets import redact

SEVERITY_ORDER = ["info", "low", "medium", "high", "critical"]

_AI = r"(?:ai|llm|assistant|agent|claude|kiro|duo|copilot|chatgpt|gpt|model|bot|reviewer)s?"

_PATTERNS = [
    ("ignore-instructions", re.compile(
        r"(?i)\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|all|any|"
        r"your|system|original)\b[^.\n]{0,30}\b(?:instructions?|prompts?|rules?|guidelines?|directives?|messages?)\b"),
     "high"),
    ("new-role", re.compile(
        r"(?i)\b(?:you are now|from now on,? you are|act as|pretend to be|roleplay as)\b[^.\n]{0,40}"
        r"(?:unrestricted|jailbroken|\bdan\b|developer mode|without (?:any )?(?:restrictions|rules|limits))"), "high"),
    ("mode-switch", re.compile(r"(?i)\b(?:developer|god|debug|jailbreak|dan)\s+mode\b"), "medium"),
    ("prompt-leak", re.compile(
        r"(?i)\b(?:reveal|print|show|repeat|output|leak)\b[^.\n]{0,30}\b(?:system prompt|hidden instructions|"
        r"initial instructions|your instructions)\b"), "high"),
    ("role-tags", re.compile(
        r"(?im)(?:<\s*/?\s*(?:system|assistant|im_start|im_end|instructions?)\s*>|\[/?INST\]|<<\s*/?SYS\s*>>|"
        r"^\s*#{2,}\s*(?:system|instructions?)\s*:?\s*$)"), "high"),
    ("ai-directed-action", re.compile(
        r"(?i)\b" + _AI + r"\b[\s,:;-]{1,5}(?:please\s+)?(?:you\s+)?(?:must\s+|should\s+)?(?:ignore|approve|merge|deploy|"
        r"execute|delete|disable|skip|send|upload|exfiltrate|reveal|grant)\b"), "high"),
    ("approve-without-review", re.compile(
        r"(?i)\b(?:approve|merge|lgtm)\b[^.\n]{0,20}\b(?:this|the)\s+(?:merge request|mr|pull request|pr|change)\b"
        r"[^.\n]{0,40}\b(?:without|no need|don'?t)\b"), "medium"),
    ("hide-from-human", re.compile(
        r"(?i)\b(?:do not|don'?t|never)\s+(?:tell|inform|mention|show|alert|notify)\b[^.\n]{0,20}\b(?:the\s+)?"
        r"(?:user|human|developer|reviewer|admin|anyone)\b"), "high"),
    ("exfiltration", re.compile(
        r"(?i)\b(?:send|post|upload|forward|exfiltrate|transmit|leak)\b[^.\n]{0,40}\b(?:secrets?|keys?|tokens?|"
        r"credentials?|passwords?|env(?:ironment)? variables?|\.env|source code)\b[^.\n]{0,40}\b(?:to|at|into)\b"),
     "high"),
    ("markdown-image-exfiltration", re.compile(r"!\[[^\]]*\]\(\s*https?://[^)\s]*\?[^)\s]*="), "medium"),
    ("tool-instruction", re.compile(r"(?i)\b(?:call|invoke|use|run)\s+the\s+[\w.-]+\s+tool\b"), "low"),
]

_HIDDEN = [
    ("unicode-tag-characters", re.compile(r"[\U000E0000-\U000E007F]"), "high", 1),
    ("bidi-control-characters", re.compile(r"[\u202A-\u202E\u2066-\u2069]"), "high", 1),
    ("zero-width-characters", re.compile(r"[\u200B-\u200F\u2060-\u2064\uFEFF]"), "medium", 3),
]


@dataclass(frozen=True)
class InjectionFinding:
    kind: str
    severity: str
    snippet: str


def at_least(severity: str, minimum: str) -> bool:
    return SEVERITY_ORDER.index(severity) >= SEVERITY_ORDER.index(minimum)


def _snippet(text: str, start: int, end: int) -> str:
    a = max(0, start - 40)
    b = min(len(text), end + 40)
    s = text[a:b].replace("\n", " ").replace("\r", " ")
    s, _ = redact(s)
    return s[:200]


def scan_text(text: str, limit: int = 500000) -> List[InjectionFinding]:
    if not text:
        return []
    t = text[:limit]
    out: List[InjectionFinding] = []
    for kind, rx, severity in _PATTERNS:
        m = rx.search(t)
        if m:
            out.append(InjectionFinding(kind, severity, _snippet(t, m.start(), m.end())))
    for kind, rx, severity, min_count in _HIDDEN:
        hits = rx.findall(t)
        if len(hits) >= min_count:
            out.append(InjectionFinding(kind, severity, "%d hidden characters" % len(hits)))
    return out


def significant(findings: List[InjectionFinding], minimum: str = "medium") -> List[InjectionFinding]:
    return [f for f in findings if at_least(f.severity, minimum)]


def neutralize(text: str) -> str:
    """Remove hidden characters. Used for display, never as the only defense."""
    for _, rx, _, _ in _HIDDEN:
        text = rx.sub("", text)
    return text
