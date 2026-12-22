"""Per-session guard state: taint, recent denials and the circuit breaker."""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from .filelock import FileLock


def safe_session_id(session_id: str, engine: str) -> str:
    sid = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id or "")[:128]
    if not sid:
        sid = "unknown-%s-%s" % (engine, datetime.now(timezone.utc).strftime("%Y%m%d"))
    return sid


class SessionState:
    def __init__(self, home: str, session_id: str) -> None:
        self.dir = os.path.join(home, "state")
        self.path = os.path.join(self.dir, session_id + ".json")
        self.lock_path = self.path + ".lock"

    def _read(self) -> Dict[str, Any]:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            # A broken state file is treated as a tripped session: fail closed.
            return {"tripped": True, "trip_reason": "state file unreadable"}

    def _write(self, data: Dict[str, Any]) -> None:
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True)
        os.replace(tmp, self.path)

    def load(self) -> Dict[str, Any]:
        return self._read()

    def update(self, fn) -> Dict[str, Any]:  # type: ignore[no-untyped-def]
        os.makedirs(self.dir, exist_ok=True)
        with FileLock(self.lock_path):
            data = self._read()
            fn(data)
            self._write(data)
            return data

    def mark_tainted(self, reason: str) -> Dict[str, Any]:
        def apply(d: Dict[str, Any]) -> None:
            d["tainted"] = True
            reasons: List[str] = d.setdefault("taint_reasons", [])
            if reason not in reasons:
                reasons.append(reason)
            del reasons[:-20]
        return self.update(apply)

    def record_deny(self, max_denies: int, window_seconds: int) -> bool:
        """Record a deny. Return True when this deny trips the breaker."""
        tripped_now = {"value": False}
        now = time.time()

        def apply(d: Dict[str, Any]) -> None:
            denies = [t for t in d.get("denies", []) if now - float(t) < window_seconds]
            denies.append(now)
            d["denies"] = denies
            if not d.get("tripped") and len(denies) >= max_denies:
                d["tripped"] = True
                d["trip_reason"] = "%d denied actions in %d seconds" % (len(denies), window_seconds)
                tripped_now["value"] = True
        self.update(apply)
        return tripped_now["value"]

    def set_project_root(self, root: str) -> None:
        def apply(d: Dict[str, Any]) -> None:
            d.setdefault("project_root", root)
        self.update(apply)

    def reset(self) -> None:
        def apply(d: Dict[str, Any]) -> None:
            root = d.get("project_root")
            d.clear()
            if root:
                d["project_root"] = root
            d["reset_at"] = datetime.now(timezone.utc).isoformat()
        self.update(apply)
