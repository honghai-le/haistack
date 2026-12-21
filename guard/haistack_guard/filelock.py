"""A small cross-platform lock file. Hooks can run in parallel."""
from __future__ import annotations

import os
import time


class LockTimeout(Exception):
    pass


class FileLock:
    def __init__(self, path: str, timeout: float = 3.0, stale_after: float = 15.0) -> None:
        self.path = path
        self.timeout = timeout
        self.stale_after = stale_after
        self._fd = None

    def __enter__(self) -> "FileLock":
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self._fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self._fd, str(os.getpid()).encode("ascii"))
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > self.stale_after:
                        os.remove(self.path)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise LockTimeout(self.path)
                time.sleep(0.02)

    def __exit__(self, *exc: object) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        try:
            os.remove(self.path)
        except OSError:
            pass
