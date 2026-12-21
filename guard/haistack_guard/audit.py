"""Append-only audit log with a hash chain.

One JSON Lines file per UTC day in ``<home>/audit``. Each record holds the
hash of the record before it, so an edit or a deleted line breaks the chain
and ``haistack-guard audit verify`` reports it. The files are shipped to an
S3 bucket with Object Lock (compliance mode, five years), which is the copy
that counts. The local chain catches tampering before shipping.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import socket
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .filelock import FileLock
from .secrets import redact

GENESIS = "0" * 64
SCHEMA_VERSION = 1


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _record_hash(record: Dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    return sha256_text(canonical(body))


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - any failure means unknown user
        return "unknown"


def _last_hash(path: str) -> str:
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return GENESIS
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        block = min(size, 65536)
        f.seek(size - block)
        tail = f.read().decode("utf-8", "replace").rstrip("\n").split("\n")[-1]
    try:
        return str(json.loads(tail)["hash"])
    except (ValueError, KeyError, TypeError):
        # The last line is broken. Chain from a marker so verify reports it.
        return "broken:" + sha256_text(tail)


def preview(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else canonical(value)
    text, _ = redact(text)
    return text[:limit]


class AuditLog:
    def __init__(self, home: str) -> None:
        self.dir = os.path.join(home, "audit")

    def path_for(self, when: Optional[datetime] = None) -> str:
        when = when or datetime.now(timezone.utc)
        return os.path.join(self.dir, when.strftime("%Y-%m-%d") + ".jsonl")

    def write(self, event: str, **fields: Any) -> Dict[str, Any]:
        os.makedirs(self.dir, exist_ok=True)
        now = datetime.now(timezone.utc)
        path = self.path_for(now)
        record: Dict[str, Any] = {
            "v": SCHEMA_VERSION,
            "ts": now.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "event": event,
            "user": _user(),
            "host": socket.gethostname(),
            "pid": os.getpid(),
        }
        for key, value in fields.items():
            if value is not None:
                record[key] = value
        with FileLock(path + ".lock"):
            record["prev"] = _last_hash(path)
            record["hash"] = _record_hash(record)
            line = canonical(record) + "\n"
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, line.encode("utf-8", "surrogatepass"))
                os.fsync(fd)
            finally:
                os.close(fd)
        return record


def verify_file(path: str) -> List[str]:
    problems: List[str] = []
    prev = GENESIS
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for number, line in enumerate(f, start=1):
            line = line.rstrip("\n")
            if not line:
                problems.append("%s:%d: empty line" % (path, number))
                continue
            try:
                record = json.loads(line)
            except ValueError:
                problems.append("%s:%d: not JSON" % (path, number))
                prev = "broken:" + sha256_text(line)
                continue
            if record.get("prev") != prev:
                problems.append("%s:%d: chain broken (prev does not match the line before)" % (path, number))
            if _record_hash(record) != record.get("hash"):
                problems.append("%s:%d: hash mismatch (the record was changed)" % (path, number))
            prev = str(record.get("hash"))
    return problems


def verify_dir(directory: str) -> List[str]:
    if not os.path.isdir(directory):
        return []
    problems: List[str] = []
    for name in sorted(os.listdir(directory)):
        if name.endswith(".jsonl"):
            problems.extend(verify_file(os.path.join(directory, name)))
    return problems
