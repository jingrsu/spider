"""Proxy pool with round-robin rotation.

At 10k-100k/day YouTube will rate-limit or block a single egress IP, so each
download picks the next proxy in the pool. Returns None when no proxies are
configured (direct connection — fine for local testing).
"""
from __future__ import annotations

import itertools
import threading

from .config import settings


class ProxyPool:
    def __init__(self, proxies: list[str]):
        self._proxies = proxies
        self._lock = threading.Lock()
        self._cycle = itertools.cycle(proxies) if proxies else None

    def next(self) -> str | None:
        if not self._cycle:
            return None
        with self._lock:
            return next(self._cycle)

    @property
    def enabled(self) -> bool:
        return bool(self._proxies)


pool = ProxyPool(settings.proxy_list)
