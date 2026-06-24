"""Cookie pool with round-robin rotation.

Public videos need no cookies. For age-restricted / members-only content you
authenticate with a Netscape ``cookies.txt``. Spreading many accounts' cookies
over the pool dilutes per-account request quotas. Configure either:

  * ``cookies_file`` — a single cookies.txt, or
  * ``cookies_dir``  — a directory of ``*.txt`` cookie files to rotate.

Returns None when neither is set (anonymous — recommended for public videos).
"""
from __future__ import annotations

import itertools
import threading
from pathlib import Path

from .config import settings


class CookiePool:
    def __init__(self, files: list[str]):
        self._files = files
        self._lock = threading.Lock()
        self._cycle = itertools.cycle(files) if files else None

    def next(self) -> str | None:
        if not self._cycle:
            return None
        with self._lock:
            return next(self._cycle)

    @property
    def enabled(self) -> bool:
        return bool(self._files)


def _discover() -> list[str]:
    if settings.cookies_dir:
        d = Path(settings.cookies_dir)
        return sorted(str(p) for p in d.glob("*.txt") if p.is_file())
    if settings.cookies_file:
        return [settings.cookies_file]
    return []


pool = CookiePool(_discover())
